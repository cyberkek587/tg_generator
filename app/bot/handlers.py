"""Хендлеры сообщений и колбэков бота.

v3.3:
- панель отчёта всегда стоит ПОД последними фото: после серии фото она
  пересылается вниз (debounce ``PANEL_DEBOUNCE_SECONDS``), а не правится наверху;
- кнопки панели: «Заголовок», «Сбросить», «Редактор», «Создать PDF»;
- «Заголовок» присылает сообщение-запрос (ForceReply); ответ на него сразу
  запускает сборку;
- без заголовка PDF собирается без шапки;
- все ответы на колбэки безопасны (``_answer`` не бросает), флаг сборки снимается
  при любой ошибке — чат не «зависает».
"""

import io
import logging
import os
import threading
import time
from dataclasses import replace
from functools import wraps

import telebot.types as types
from pypdf import PdfReader

from app.bot import bot
from app.bot.keyboards import constructor_keyboard, pdf_editor_keyboard, retry_keyboard, webapp_keyboard
from app.bot.panel import panel_keyboard, render_panel
from app.bot.sessions import chat_state_lock, get_session, is_building, mark_building, reset_session
from app.bot.texts import (
    ACCESS_DENIED,
    ACCESS_DENIED_CALLBACK,
    BTN_CONSTRUCTOR,
    BUILD_IN_PROGRESS,
    CANCELLED,
    COMMAND_CANCEL,
    COMMAND_HELP,
    COMMAND_NEW,
    ERROR_BUILD,
    ERROR_FILE_TYPE,
    ERROR_NO_IMAGES,
    HELP_TEXT,
    HINT_NO_PHOTOS,
    NEW_REPORT,
    PHOTO_LIMIT,
    SESSION_EXPIRED,
    START_TEXT,
    STATUS_BUILDING,
    STATUS_PROGRESS,
    STATUS_REBUILDING,
    TITLE_PLACEHOLDER,
    TITLE_PROMPT,
    TOAST_BUILD_EMPTY,
    TOAST_BUILD_STARTED,
    TOAST_RESET,
    UNKNOWN_COMMAND,
)
from app.config import ALLOWED_USERS, APP_URL, MAX_FILE_BYTES, MAX_FILE_MB, MAX_PHOTOS
from app.services.jobs import (
    JobRecord,
    rebuild,
    registry,
    run_build,
    send_result,
    submit_job,
)
from app.services.pdf import PdfOptions
from app.services.pdf_editor import PDF_EDIT_MAX_PAGES, create_pdf_token, discard_pdf, pdf_job_id, register_pdf
from app.services.tg_files import download_file_from_telegram
from app.storage import create_job_dir, remove_job

logger = logging.getLogger("tg_generator.handlers")

ALBUM_DEBOUNCE_SECONDS = 1.2
PANEL_DEBOUNCE_SECONDS = 1.0
CHAT_ACTION_INTERVAL_SECONDS = 4.0
PROGRESS_INTERVAL_SECONDS = 2.0
MAX_TITLE_LENGTH = 200


# --- Безопасные обёртки над Telegram API ---


def _answer(call, text: str | None = None, show_alert: bool = False) -> None:
    """Ответ на колбэк. Никогда не бросает: «query is too old» не должен рвать логику."""
    if call is None:
        return
    try:
        bot.answer_callback_query(call.id, text=text, show_alert=show_alert)
    except Exception:  # noqa: BLE001
        logger.debug("answer_callback_query failed", exc_info=True)


def _send(chat_id: int, text: str, **kwargs) -> int | None:
    """Отправляет сообщение, возвращает message_id или None."""
    try:
        message = bot.send_message(chat_id, text, **kwargs)
    except Exception:  # noqa: BLE001
        logger.warning("send_message failed for chat %s", chat_id, exc_info=True)
        return None
    message_id = getattr(message, "message_id", None)
    return message_id if isinstance(message_id, int) else None


def _delete(chat_id: int, message_id: int | None) -> None:
    if not message_id:
        return
    try:
        bot.delete_message(chat_id, message_id)
    except Exception:  # noqa: BLE001
        logger.debug("delete_message failed in chat %s", chat_id, exc_info=True)


def _edit(chat_id: int, message_id: int, text: str, markup=None, parse_mode: str | None = None) -> bool:
    """Правит сообщение. True — получилось (или текст не изменился)."""
    try:
        bot.edit_message_text(
            chat_id=chat_id,
            message_id=message_id,
            text=text,
            reply_markup=markup,
            parse_mode=parse_mode,
        )
        return True
    except Exception as exc:  # noqa: BLE001
        if "not modified" in str(exc):
            return True
        logger.debug("edit_message_text failed in chat %s: %s", chat_id, exc)
        return False


def check_authorization(func):
    """Пускает к боту только пользователей из белого списка (если он задан)."""

    @wraps(func)
    def wrapper(message_or_call, *args, **kwargs):
        if isinstance(message_or_call, types.CallbackQuery):
            chat_id = message_or_call.message.chat.id
            user_id = message_or_call.from_user.id
            is_callback = True
        else:
            chat_id = message_or_call.chat.id
            user_id = message_or_call.from_user.id
            is_callback = False

        if ALLOWED_USERS and user_id not in ALLOWED_USERS:
            logger.warning("Unauthorized access attempt by user %s in chat %s", user_id, chat_id)
            if is_callback:
                _answer(message_or_call, ACCESS_DENIED_CALLBACK, show_alert=True)
            else:
                _send(chat_id, ACCESS_DENIED)
            return
        return func(message_or_call, *args, **kwargs)

    return wrapper


def _touch(session, message_id) -> None:
    """Запоминает последнее сообщение чата: панель должна быть ниже него."""
    if isinstance(message_id, int) and message_id > session.last_seen_message_id:
        session.last_seen_message_id = message_id


# --- Панель: всегда под последними фото ---


def _schedule_panel(chat_id: int) -> None:
    """Откладывает обновление панели: серия фото → одна панель внизу."""
    session = get_session(chat_id)
    with chat_state_lock(chat_id):
        if session.panel_timer is not None:
            session.panel_timer.cancel()
        timer = threading.Timer(PANEL_DEBOUNCE_SECONDS, _panel_flush, args=(chat_id,))
        timer.daemon = True
        session.panel_timer = timer
        timer.start()


def _panel_refresh(chat_id: int, session=None) -> None:
    """Совместимость со старым именем."""
    _schedule_panel(chat_id)


def _panel_flush(chat_id: int) -> None:
    """Показывает актуальную панель под последним сообщением чата.

    Панель — последнее сообщение → правится на месте. Ниже неё что-то появилось
    (фото, текст) → старая удаляется, новая отправляется вниз.
    Фото нет → панели нет.
    """
    session = get_session(chat_id)
    with chat_state_lock(chat_id):
        session.panel_timer = None
        panel_id = session.panel_msg_id
        if not session.photos:
            session.panel_msg_id = None
            _delete(chat_id, panel_id)
            return

        text = render_panel(session)
        markup = panel_keyboard(session)
        if panel_id and session.last_seen_message_id <= panel_id:
            if _edit(chat_id, panel_id, text, markup, parse_mode="HTML"):
                return
        session.panel_msg_id = None
        _delete(chat_id, panel_id)
        new_id = _send(chat_id, text, reply_markup=markup, parse_mode="HTML")
        session.panel_msg_id = new_id
        _touch(session, new_id)


def _drop_report_messages(chat_id: int, session) -> None:
    """Удаляет панель и запрос заголовка (перед сбросом сессии)."""
    _delete(chat_id, session.panel_msg_id)
    _delete(chat_id, session.prompt_msg_id)
    session.panel_msg_id = None
    session.prompt_msg_id = None


# --- Фото ---


def _append_photo_locked(chat_id: int, session, file_id: str, caption: str | None) -> bool:
    """Добавляет фото в сессию (вызывать под chat_state_lock). False — лимит."""
    if len(session.photos) >= MAX_PHOTOS:
        return False
    session.photos.append(file_id)
    if caption and not session.title:
        session.title = caption.strip()[:MAX_TITLE_LENGTH]
    return True


def _album_flush(chat_id: int) -> None:
    """Добавляет накопленные фото альбомов в сессию и сразу ставит панель вниз."""
    session = get_session(chat_id)
    over_limit = False
    with chat_state_lock(chat_id):
        session.album_timer = None
        if not session.albums:
            return
        entries: list[tuple[int, str, str | None]] = []
        for group in session.albums.values():
            entries.extend(group)
        session.albums.clear()
        entries.sort(key=lambda entry: entry[0])
        caption = next((text for _, _, text in entries if text), None)
        for _, file_id, _ in entries:
            if not _append_photo_locked(chat_id, session, file_id, None):
                over_limit = True
                break
        if caption and not session.title:
            session.title = caption.strip()[:MAX_TITLE_LENGTH]
    if over_limit:
        _send(chat_id, PHOTO_LIMIT.format(limit=MAX_PHOTOS))
    _panel_flush(chat_id)


def _album_schedule_locked(chat_id: int, session) -> None:
    if session.album_timer is not None:
        session.album_timer.cancel()
    timer = threading.Timer(ALBUM_DEBOUNCE_SECONDS, _album_flush, args=(chat_id,))
    timer.daemon = True
    session.album_timer = timer
    timer.start()


def _receive_file(message, file_id: str) -> None:
    chat_id = message.chat.id
    session = get_session(chat_id)
    with chat_state_lock(chat_id):
        _touch(session, message.message_id)
        if message.media_group_id:
            session.albums.setdefault(message.media_group_id, []).append(
                (message.message_id, file_id, message.caption)
            )
            _album_schedule_locked(chat_id, session)
            return
        added = _append_photo_locked(chat_id, session, file_id, message.caption)
    if not added:
        _send(chat_id, PHOTO_LIMIT.format(limit=MAX_PHOTOS))
    _schedule_panel(chat_id)


@bot.message_handler(content_types=["photo"])
@check_authorization
def handle_photo(message):
    _receive_file(message, message.photo[-1].file_id)


@bot.message_handler(content_types=["document"])
@check_authorization
def handle_document(message):
    mime = (getattr(message.document, "mime_type", "") or "").lower()
    filename = (getattr(message.document, "file_name", "") or "").lower()
    if mime == "application/pdf" or filename.endswith(".pdf"):
        _receive_pdf(message)
        return
    if not mime.startswith("image/"):
        _send(message.chat.id, ERROR_FILE_TYPE)
        return
    _receive_file(message, message.document.file_id)


def _receive_pdf(message) -> None:
    """Сохраняет PDF в изолированный каталог и предлагает открыть редактор."""
    chat_id = message.chat.id
    if getattr(message.chat, "type", "private") != "private":
        _send(chat_id, "📄 Для редактирования PDF отправьте файл боту в личный чат.")
        return
    # Bot API не отдаёт ботам файлы больше MAX_FILE_BYTES: размер проверяем до getFile, иначе
    # отказ придёт от Telegram, а пользователь получит совет «проверьте, что файл не повреждён».
    if (getattr(message.document, "file_size", 0) or 0) > MAX_FILE_BYTES:
        _send(
            chat_id,
            f"❌ PDF больше {MAX_FILE_MB} МБ — Telegram не даёт ботам скачивать такие файлы. Пришлите его поменьше.",
        )
        return
    token = None
    job_id = None
    try:
        file_info = bot.get_file(message.document.file_id)
        source_name = getattr(message.document, "file_name", "") or ""
        token = create_pdf_token(message.document.file_id, chat_id, message.from_user.id, source_name)
        job_id = pdf_job_id(token)

        data = download_file_from_telegram(file_info.file_path)
        if len(data) > MAX_FILE_BYTES:
            raise ValueError("PDF exceeds upload limit")
        reader = PdfReader(io.BytesIO(data), strict=False)
        if not reader.pages or len(reader.pages) > PDF_EDIT_MAX_PAGES:
            raise ValueError("unsupported PDF page count")
        job_dir = create_job_dir(job_id)
        path = os.path.join(job_dir, "source.pdf")
        with open(path, "wb") as handle:
            handle.write(data)
        register_pdf(token, chat_id, message.from_user.id, path)
        sent_id = _send(
            chat_id,
            f"📄 PDF загружен · {len(reader.pages)} стр. Откройте редактор:",
            reply_markup=pdf_editor_keyboard(token, chat_id),
        )
        if sent_id is None:
            discard_pdf(token)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Cannot prepare PDF editor for chat %s: %s", chat_id, exc)
        if token:
            discard_pdf(token)
        if job_id:
            remove_job(job_id)
        _send(chat_id, "❌ Не удалось открыть PDF. Проверьте, что файл не повреждён, и отправьте его ещё раз.")


# --- Команды ---


def _reset_chat(chat_id: int) -> None:
    session = get_session(chat_id)
    with chat_state_lock(chat_id):
        _drop_report_messages(chat_id, session)
        reset_session(chat_id)


@bot.message_handler(commands=["start"])
@check_authorization
def cmd_start(message):
    chat_id = message.chat.id
    _reset_chat(chat_id)
    _touch(get_session(chat_id), message.message_id)
    _send(chat_id, START_TEXT, reply_markup=webapp_keyboard(), parse_mode="HTML")


@bot.message_handler(commands=["new", "reset"])
@check_authorization
def cmd_new(message):
    chat_id = message.chat.id
    _reset_chat(chat_id)
    _touch(get_session(chat_id), message.message_id)
    _send(chat_id, NEW_REPORT)


@bot.message_handler(commands=["cancel"])
@check_authorization
def cmd_cancel(message):
    chat_id = message.chat.id
    _reset_chat(chat_id)
    _touch(get_session(chat_id), message.message_id)
    _send(chat_id, CANCELLED)


@bot.message_handler(commands=["help"])
@check_authorization
def cmd_help(message):
    _send(message.chat.id, HELP_TEXT, parse_mode="HTML")


# --- Текст: заголовок ---


@bot.message_handler(content_types=["text"])
@check_authorization
def handle_text(message):
    chat_id = message.chat.id
    session = get_session(chat_id)
    text = (message.text or "").strip()

    # Неизвестная команда «/foo» не должна становиться заголовком (FIX-15)
    if text.startswith("/"):
        _touch(session, message.message_id)
        _send(chat_id, UNKNOWN_COMMAND)
        return

    auto_build = False
    with chat_state_lock(chat_id):
        _touch(session, message.message_id)
        if not session.photos:
            session.awaiting_title = False
            prompt_id, session.prompt_msg_id = session.prompt_msg_id, None
            has_photos = False
        else:
            has_photos = True
            session.title = text[:MAX_TITLE_LENGTH] or None
            auto_build = session.awaiting_title
            session.awaiting_title = False
            prompt_id, session.prompt_msg_id = session.prompt_msg_id, None

    _delete(chat_id, prompt_id)
    if not has_photos:
        _send(chat_id, HINT_NO_PHOTOS, reply_markup=constructor_keyboard())
        return
    if auto_build:
        # Ответ на «Напишите заголовок» — сразу собираем PDF
        _start_build(chat_id, session)
    else:
        _schedule_panel(chat_id)


# --- Колбэки панели ---


@bot.callback_query_handler(func=lambda call: call.data == "p:title")
@check_authorization
def cb_title(call):
    """«Заголовок» → отдельное сообщение-запрос с полем ввода (не всплывашка)."""
    chat_id = call.message.chat.id
    session = get_session(chat_id)
    if not session.photos:
        _answer(call, TOAST_BUILD_EMPTY)
        return
    _answer(call)
    with chat_state_lock(chat_id):
        old_prompt = session.prompt_msg_id
        session.awaiting_title = True
    _delete(chat_id, old_prompt)
    prompt_id = _send(
        chat_id,
        TITLE_PROMPT,
        reply_markup=types.ForceReply(input_field_placeholder=TITLE_PLACEHOLDER),
    )
    with chat_state_lock(chat_id):
        session.prompt_msg_id = prompt_id
        _touch(session, prompt_id)


@bot.callback_query_handler(func=lambda call: call.data in ("p:reset", "p:new"))
@check_authorization
def cb_reset(call):
    chat_id = call.message.chat.id
    _reset_chat(chat_id)
    _answer(call, TOAST_RESET)
    _touch(get_session(chat_id), _send(chat_id, CANCELLED))


# --- Сборка ---


def _show_status(chat_id: int, panel_id: int | None, panel_is_last: bool, text: str) -> int | None:
    """Статус сборки: на месте панели, если она последняя, иначе новым сообщением внизу."""
    if panel_id and panel_is_last and _edit(chat_id, panel_id, text):
        return panel_id
    _delete(chat_id, panel_id)
    return _send(chat_id, text)


def _start_build(chat_id: int, session, call=None) -> None:
    """Забирает фото из сессии, показывает статус и ставит сборку в очередь."""
    with chat_state_lock(chat_id):
        if not session.photos:
            _answer(call, TOAST_BUILD_EMPTY)
            return
        if is_building(chat_id, session):
            _answer(call, BUILD_IN_PROGRESS)
            return
        mark_building(session, True)
        title = (session.title or "").strip()  # без заголовка — PDF без шапки
        opts = PdfOptions(color=session.color, per_page=session.per_page)
        file_ids = list(session.photos)
        panel_id = session.panel_msg_id
        panel_is_last = bool(panel_id) and session.last_seen_message_id <= (panel_id or 0)
        prompt_id = session.prompt_msg_id
        session.photos = []
        session.title = None
        session.panel_msg_id = None
        session.prompt_msg_id = None
        session.awaiting_title = False
        session.albums.clear()
        session.cancel_timers()

    _answer(call, TOAST_BUILD_STARTED)
    try:
        _delete(chat_id, prompt_id)
        status_id = _show_status(chat_id, panel_id, panel_is_last, STATUS_BUILDING.format(count=len(file_ids)))
        submit_job(_build_task, chat_id, title, file_ids, opts, status_id)
    except Exception:  # noqa: BLE001 - не оставляем чат «занятым» и фото потерянными
        logger.exception("Cannot start build for chat %s", chat_id)
        with chat_state_lock(chat_id):
            mark_building(session, False)
            session.photos = file_ids + session.photos
            session.title = session.title or title or None
        _send(chat_id, ERROR_BUILD)
        _schedule_panel(chat_id)


@bot.callback_query_handler(func=lambda call: call.data == "p:build")
@check_authorization
def cb_build(call):
    chat_id = call.message.chat.id
    session = get_session(chat_id)
    _start_build(chat_id, session, call)


def _ticker(chat_id: int, stop: threading.Event) -> None:
    """Показывает «отправляю документ», пока идёт сборка."""
    while not stop.wait(CHAT_ACTION_INTERVAL_SECONDS):
        try:
            bot.send_chat_action(chat_id, "upload_document")
        except Exception:  # noqa: BLE001
            logger.debug("chat_action failed for %s", chat_id, exc_info=True)


def _edit_status(chat_id: int, status_id: int | None, text: str, markup=None) -> None:
    if status_id:
        _edit(chat_id, status_id, text, markup)


def _progress_reporter(chat_id: int, status_id: int | None):
    last = 0.0

    def progress(done: int, total: int) -> None:
        nonlocal last
        now = time.monotonic()
        if now - last < PROGRESS_INTERVAL_SECONDS:
            return
        last = now
        _edit_status(chat_id, status_id, STATUS_PROGRESS.format(done=done, total=total))

    return progress


def _finish_building(chat_id: int) -> None:
    mark_building(get_session(chat_id), False)


def _build_task(chat_id: int, title: str, file_ids: list[str], opts: PdfOptions, status_id: int | None) -> None:
    """Фоновая задача: собрать PDF, прислать документ и убрать статус."""
    stop = threading.Event()
    threading.Thread(target=_ticker, args=(chat_id, stop), daemon=True).start()
    try:
        result = run_build(chat_id, title, file_ids=file_ids, opts=opts, progress=_progress_reporter(chat_id, status_id))
    finally:
        stop.set()
        _finish_building(chat_id)

    if not result.ok:
        text = ERROR_NO_IMAGES if result.error == "empty" else ERROR_BUILD
        markup = retry_keyboard(result.job_id) if result.job_id and registry.get(result.job_id) else None
        _edit_status(chat_id, status_id, text, markup)
        return

    registry.add(
        JobRecord(
            job_id=result.job_id,
            chat_id=chat_id,
            title=title,
            source="chat",
            opts=opts,
            prepared_paths=result.prepared_paths,
            skipped=result.skipped,
            source_file_ids=list(file_ids),
        )
    )
    try:
        send_result(chat_id, title, result, opts)
    except Exception:  # noqa: BLE001
        logger.exception("Cannot send result to chat %s", chat_id)
        _edit_status(chat_id, status_id, ERROR_BUILD, retry_keyboard(result.job_id))
        return
    _delete(chat_id, status_id)


# --- Пересборка готового отчёта ---


def _rebuild_task(chat_id: int, job_id: str, opts: PdfOptions, status_id: int | None) -> None:
    """Фоновая задача: пересборка готового отчёта в другом режиме."""
    stop = threading.Event()
    threading.Thread(target=_ticker, args=(chat_id, stop), daemon=True).start()
    try:
        result = rebuild(chat_id, job_id, opts)
    finally:
        stop.set()
        _finish_building(chat_id)

    if not result.ok:
        _edit_status(chat_id, status_id, ERROR_BUILD, retry_keyboard(job_id))
        return

    record = registry.get(job_id)
    title = record.title if record else ""
    try:
        send_result(chat_id, title, result, opts)
    except Exception:  # noqa: BLE001
        logger.exception("Cannot send rebuilt result to chat %s", chat_id)
        _edit_status(chat_id, status_id, ERROR_BUILD, retry_keyboard(job_id))
        return

    if record:
        registry.add(
            JobRecord(
                job_id=job_id,
                chat_id=chat_id,
                title=record.title,
                source=record.source,
                opts=opts,
                prepared_paths=result.prepared_paths,
                skipped=result.skipped,
                source_file_ids=record.source_file_ids,
                source_paths=record.source_paths,
            )
        )
    _delete(chat_id, status_id)


def _start_rebuild(call, job_id: str, opts: PdfOptions) -> None:
    """Статус пересборки — отдельное сообщение; исходный PDF не трогаем (FIX-4)."""
    chat_id = call.message.chat.id
    session = get_session(chat_id)
    with chat_state_lock(chat_id):
        if is_building(chat_id, session):
            _answer(call, BUILD_IN_PROGRESS)
            return
        mark_building(session, True)
    _answer(call, TOAST_BUILD_STARTED)
    try:
        status_id = _send(chat_id, STATUS_REBUILDING)
        submit_job(_rebuild_task, chat_id, job_id, opts, status_id)
    except Exception:  # noqa: BLE001
        logger.exception("Cannot start rebuild for chat %s", chat_id)
        _finish_building(chat_id)
        _send(chat_id, ERROR_BUILD)


def parse_rebuild_target(data: str, current: PdfOptions) -> PdfOptions | None:
    """``r:<job>:c:<0|1>`` / ``r:<job>:l:<1|2|4>`` → новые opts (остальное как было)."""
    parts = data.split(":")
    if len(parts) != 4:
        return None
    _, _, kind, value = parts
    if kind == "c" and value in ("0", "1"):
        return replace(current, color=value == "1")
    if kind == "l" and value in ("1", "2", "4"):
        return replace(current, per_page=int(value))
    return None


@bot.callback_query_handler(func=lambda call: bool(call.data) and call.data.startswith("r:"))
@check_authorization
def cb_rebuild(call):
    chat_id = call.message.chat.id
    parts = call.data.split(":")
    job_id = parts[1] if len(parts) > 1 else ""
    record = registry.get(job_id)
    opts = parse_rebuild_target(call.data, record.opts) if record and record.chat_id == chat_id else None
    if opts is None:
        _answer(call, SESSION_EXPIRED, show_alert=True)
        return
    _start_rebuild(call, job_id, opts)


# --- Повтор упавшей сборки ---


@bot.callback_query_handler(func=lambda call: bool(call.data) and call.data.startswith("retry:"))
@check_authorization
def cb_retry(call):
    """Повтор упавшей сборки из исходников (FIX-5)."""
    _start_retry(call)


def _start_retry(call) -> None:
    chat_id = call.message.chat.id
    job_id = call.data.split(":", 1)[1]
    record = registry.get(job_id)
    if record is None or record.chat_id != chat_id:
        _answer(call, SESSION_EXPIRED, show_alert=True)
        return
    session = get_session(chat_id)
    with chat_state_lock(chat_id):
        if is_building(chat_id, session):
            _answer(call, BUILD_IN_PROGRESS)
            return
        mark_building(session, True)
    count = len(record.source_file_ids or record.source_paths)
    status_id = call.message.message_id
    _answer(call, TOAST_BUILD_STARTED)
    try:
        _edit_status(chat_id, status_id, STATUS_BUILDING.format(count=count))
        submit_job(_retry_task, chat_id, job_id, status_id)
    except Exception:  # noqa: BLE001
        logger.exception("Cannot start retry for chat %s", chat_id)
        _finish_building(chat_id)


def _retry_task(chat_id: int, job_id: str, status_id: int | None) -> None:
    """Фоновая задача: полный run_build из исходников с теми же opts (FIX-5)."""
    record = registry.get(job_id)
    if record is None or record.chat_id != chat_id:
        _finish_building(chat_id)
        _edit_status(chat_id, status_id, SESSION_EXPIRED)
        return

    stop = threading.Event()
    threading.Thread(target=_ticker, args=(chat_id, stop), daemon=True).start()
    try:
        result = run_build(
            chat_id,
            record.title,
            file_ids=record.source_file_ids or None,
            local_paths=record.source_paths or None,
            opts=record.opts,
            progress=_progress_reporter(chat_id, status_id),
            source=record.source or "chat",
        )
    finally:
        stop.set()
        _finish_building(chat_id)

    if not result.ok:
        text = ERROR_NO_IMAGES if result.error == "empty" else ERROR_BUILD
        markup = retry_keyboard(result.job_id) if result.job_id and registry.get(result.job_id) else None
        _edit_status(chat_id, status_id, text, markup)
        return

    registry.add(
        JobRecord(
            job_id=result.job_id,
            chat_id=chat_id,
            title=record.title,
            source=record.source,
            opts=record.opts,
            prepared_paths=result.prepared_paths,
            skipped=result.skipped,
            source_file_ids=record.source_file_ids,
            source_paths=record.source_paths,
        )
    )
    try:
        send_result(chat_id, record.title, result, record.opts)
    except Exception:  # noqa: BLE001
        logger.exception("Cannot send retried result to chat %s", chat_id)
        _edit_status(chat_id, status_id, ERROR_BUILD, retry_keyboard(result.job_id))
        return
    _delete(chat_id, status_id)


def setup_bot_menu() -> None:
    """Регистрирует команды и кнопку меню Mini App (сеть, ошибки не критичны)."""
    try:
        bot.set_my_commands(
            [
                types.BotCommand("new", COMMAND_NEW),
                types.BotCommand("cancel", COMMAND_CANCEL),
                types.BotCommand("help", COMMAND_HELP),
            ]
        )
        bot.set_chat_menu_button(
            menu_button=types.MenuButtonWebApp(
                type="web_app",
                text=BTN_CONSTRUCTOR,
                web_app=types.WebAppInfo(url=APP_URL or "https://example.com/app"),
            )
        )
    except Exception:  # noqa: BLE001
        logger.warning("Cannot set bot commands/menu", exc_info=True)
