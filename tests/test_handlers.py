"""Хендлеры чата (v3.3): панель под фото, заголовок-запрос, сборка без зависаний."""

import threading
import time
import types as pytypes
from unittest import mock

import pytest
from telebot.types import CallbackQuery, Chat, Message, User

from app.bot import handlers
from app.bot.handlers import (
    _album_flush,
    _panel_flush,
    cb_build,
    cb_rebuild,
    cb_reset,
    cb_title,
    cmd_cancel,
    handle_document,
    handle_photo,
    handle_text,
)
from app.bot.keyboards import result_keyboard
from app.bot.sessions import get_session, mark_building, reset_session
from app.config import MAX_FILE_BYTES, MAX_FILE_MB, MAX_PHOTOS
from app.services import pdf_editor
from app.services.jobs import BuildResult, JobRecord, registry
from app.services.pdf import PdfOptions as PdfOpts


@pytest.fixture(autouse=True)
def sync_panel(monkeypatch):
    """Панель обновляется синхронно, а сеть Telegram замокана по умолчанию."""
    monkeypatch.setattr(handlers, "_schedule_panel", handlers._panel_flush)
    with (
        mock.patch("app.bot.bot.send_message", return_value=mock.Mock(message_id=1000)),
        mock.patch("app.bot.bot.edit_message_text"),
        mock.patch("app.bot.bot.delete_message"),
        mock.patch("app.bot.bot.answer_callback_query"),
        mock.patch("app.bot.bot.send_chat_action"),
    ):
        yield


def _message(chat_id=1, text=None, file_id="file_1", caption=None, message_id=10, media_group_id=None):
    return pytypes.SimpleNamespace(
        chat=pytypes.SimpleNamespace(id=chat_id),
        from_user=pytypes.SimpleNamespace(id=chat_id),
        message_id=message_id,
        text=text,
        caption=caption,
        media_group_id=media_group_id,
        photo=[pytypes.SimpleNamespace(file_id=file_id)],
        document=None,
        content_type="photo",
    )


def _document_message(
    chat_id=1, mime="image/png", file_id="doc_1", message_id=11, file_name="image.png", file_size=128
):
    return pytypes.SimpleNamespace(
        chat=pytypes.SimpleNamespace(id=chat_id),
        from_user=pytypes.SimpleNamespace(id=chat_id),
        message_id=message_id,
        text=None,
        caption=None,
        media_group_id=None,
        photo=None,
        document=pytypes.SimpleNamespace(file_id=file_id, mime_type=mime, file_name=file_name, file_size=file_size),
        content_type="document",
    )


def _callback(chat_id=1, data="p:build", message_id=20):
    return CallbackQuery(
        id="cb1",
        from_user=User(id=chat_id, is_bot=False, first_name="A"),
        message=Message(
            message_id=message_id,
            from_user=User(id=chat_id, is_bot=False, first_name="A"),
            date=0,
            chat=Chat(id=chat_id, type="private"),
            content_type="text",
            options={},
            json_string="{}",
        ),
        chat_instance="ci",
        data=data,
        json_string="{}",
    )


# --- Панель под фото ---


def test_photo_is_added_and_panel_sent():
    reset_session(1)
    with mock.patch("app.bot.bot.send_message", return_value=mock.Mock(message_id=100)) as send:
        handle_photo(_message(1, message_id=10))
    session = get_session(1)
    assert session.photos == ["file_1"]
    assert "📄" in send.call_args[0][1]
    assert session.panel_msg_id == 100


def test_pdf_document_registers_editor_and_does_not_enter_photo_panel():
    message = _document_message(chat_id=901, mime="application/pdf", file_name="source.pdf")
    file_info = pytypes.SimpleNamespace(file_path="documents/source.pdf", file_size=128)
    with (
        mock.patch("app.bot.bot.get_file", return_value=file_info),
        mock.patch("app.bot.handlers.download_file_from_telegram", return_value=_valid_pdf()),
        mock.patch("app.bot.handlers.register_pdf") as register,
        mock.patch("app.bot.handlers._send") as send,
    ):
        handle_document(message)
    register.assert_called_once()
    assert register.call_args.args[1:3] == (901, 901)
    # Имя файла едет внутри подписанного токена — по нему называется результат редактора
    assert pdf_editor._token_claims(register.call_args.args[0])["n"] == "source.pdf"
    args, kwargs = send.call_args
    assert args[0] == 901
    assert "1 стр." in args[1]
    buttons = kwargs["reply_markup"].keyboard[0][0]
    assert buttons.text == "✏️ Редактор"
    assert "pdf_edit=" in buttons.web_app.url
    assert "chat_id=901" in buttons.web_app.url
    assert get_session(901).photos == []


def test_pdf_document_in_group_is_rejected_without_creating_editor(monkeypatch):
    message = _document_message(chat_id=-901, mime="application/pdf", file_name="source.pdf")
    message.chat.type = "group"
    with (
        mock.patch("app.bot.bot.get_file") as get_file,
        mock.patch("app.bot.handlers.register_pdf") as register,
        mock.patch("app.bot.handlers._send") as send,
    ):
        handle_document(message)
    get_file.assert_not_called()
    register.assert_not_called()
    assert "личный чат" in send.call_args.args[1]


def test_oversized_pdf_is_rejected_before_download_or_registration():
    """Больше лимита Bot API: отказ до getFile — иначе Telegram отвечает «file is too big»,
    а пользователь получает совет проверить файл."""
    message = _document_message(
        chat_id=902, mime="application/pdf", file_name="large.pdf", file_size=MAX_FILE_BYTES + 1
    )
    with (
        mock.patch("app.bot.bot.get_file") as get_file,
        mock.patch("app.bot.handlers.download_file_from_telegram") as download,
        mock.patch("app.bot.handlers.register_pdf") as register,
        mock.patch("app.bot.handlers._send") as send,
    ):
        handle_document(message)
    get_file.assert_not_called()
    download.assert_not_called()
    register.assert_not_called()
    text = send.call_args.args[1]
    assert f"больше {MAX_FILE_MB} МБ" in text
    assert "повреждён" not in text


def _valid_pdf():
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    output = __import__("io").BytesIO()
    writer.write(output)
    return output.getvalue()


def test_panel_moves_below_new_photos():
    """Новое фото ниже панели → старая панель удаляется, новая уходит вниз."""
    reset_session(2)
    session = get_session(2)
    session.photos = ["a"]
    session.panel_msg_id = 50
    session.last_seen_message_id = 50
    with (
        mock.patch("app.bot.bot.send_message", return_value=mock.Mock(message_id=61)) as send,
        mock.patch("app.bot.bot.delete_message") as delete,
        mock.patch("app.bot.bot.edit_message_text") as edit,
    ):
        handle_photo(_message(2, file_id="b", message_id=60))
    delete.assert_called_once_with(2, 50)
    edit.assert_not_called()
    assert "2 фото" in send.call_args[0][1]
    assert session.panel_msg_id == 61


def test_panel_is_edited_in_place_when_it_is_last():
    reset_session(3)
    session = get_session(3)
    session.photos = ["a"]
    session.panel_msg_id = 70
    session.last_seen_message_id = 70
    with mock.patch("app.bot.bot.send_message") as send, mock.patch("app.bot.bot.edit_message_text") as edit:
        _panel_flush(3)
    edit.assert_called_once()
    send.assert_not_called()


def test_panel_buttons():
    reset_session(4)
    session = get_session(4)
    session.photos = ["a"]
    with mock.patch("app.bot.bot.send_message", return_value=mock.Mock(message_id=80)) as send:
        _panel_flush(4)
    markup = send.call_args.kwargs["reply_markup"]
    texts = [button.text for row in markup.keyboard for button in row]
    assert texts == ["✍️ Заголовок", "🗑 Сбросить", "Редактор", "✅ Создать PDF"]


def test_no_panel_without_photos():
    """Пустой отчёт не показывает панель «Фото: 0»."""
    reset_session(5)
    session = get_session(5)
    session.panel_msg_id = 90
    with mock.patch("app.bot.bot.send_message") as send, mock.patch("app.bot.bot.delete_message") as delete:
        _panel_flush(5)
    send.assert_not_called()
    delete.assert_called_once_with(5, 90)
    assert session.panel_msg_id is None


def test_album_photos_are_batched_in_order():
    reset_session(6)
    session = get_session(6)
    for index, file_id in reversed(list(enumerate(["a", "b", "c"]))):
        handle_photo(_message(6, file_id=file_id, message_id=51 + index, media_group_id="g1"))
    assert session.photos == []
    _album_flush(6)
    assert session.photos == ["a", "b", "c"]
    assert session.panel_msg_id == 1000


def test_album_caption_becomes_title():
    reset_session(7)
    session = get_session(7)
    handle_photo(_message(7, file_id="a", message_id=61, caption="Такса парк", media_group_id="g1"))
    handle_photo(_message(7, file_id="b", message_id=62, media_group_id="g1"))
    _album_flush(7)
    assert session.photos == ["a", "b"]
    assert session.title == "Такса парк"


def test_photo_limit_is_enforced():
    reset_session(8)
    session = get_session(8)
    session.photos = [f"f{i}" for i in range(MAX_PHOTOS)]
    with mock.patch("app.bot.bot.send_message", return_value=mock.Mock(message_id=5)) as send:
        handle_photo(_message(8, file_id="extra", message_id=71))
    assert len(session.photos) == MAX_PHOTOS
    assert any("60" in call.args[1] for call in send.call_args_list)


def test_image_document_is_accepted():
    reset_session(9)
    handle_document(_document_message(9, mime="image/png"))
    assert get_session(9).photos == ["doc_1"]


def test_non_image_document_is_rejected():
    reset_session(10)
    with mock.patch("app.bot.bot.send_message") as send:
        handle_document(_document_message(10, mime="application/msword", file_name="report.doc"))
    assert "не фото" in send.call_args[0][1]
    assert get_session(10).photos == []


def test_parallel_photos_create_single_panel():
    """FIX-14: два фото параллельно — панель одна."""
    reset_session(11)
    send_calls = []

    def slow_send(chat_id, text, **kwargs):
        time.sleep(0.05)
        send_calls.append(text)
        return mock.Mock(message_id=500)

    with mock.patch("app.bot.bot.send_message", side_effect=slow_send):
        threads = [
            threading.Thread(target=handle_photo, args=(_message(11, file_id=f"f{index}", message_id=30 + index),))
            for index in range(2)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)

    assert len(send_calls) == 1
    assert sorted(get_session(11).photos) == ["f0", "f1"]


# --- Заголовок ---


def test_text_becomes_title_and_panel_moves_down():
    reset_session(12)
    session = get_session(12)
    session.photos = ["a"]
    session.panel_msg_id = 80
    session.last_seen_message_id = 80
    with mock.patch("app.bot.bot.send_message", return_value=mock.Mock(message_id=82)) as send:
        handle_text(_message(12, text="Отчёт по объекту", message_id=81))
    assert session.title == "Отчёт по объекту"
    assert "Отчёт по объекту" in send.call_args[0][1]


def test_text_without_photos_gives_hint():
    reset_session(13)
    with mock.patch("app.bot.bot.send_message") as send:
        handle_text(_message(13, text="привет", message_id=90))
    assert "Пришлите фото" in send.call_args[0][1]


def test_title_button_sends_prompt_message():
    """«Заголовок» — сообщение с полем ввода, а не всплывающее уведомление."""
    reset_session(14)
    session = get_session(14)
    session.photos = ["a"]
    with mock.patch("app.bot.bot.send_message", return_value=mock.Mock(message_id=300)) as send:
        cb_title(_callback(14, "p:title"))
    assert "заголов" in send.call_args[0][1].lower()
    assert send.call_args.kwargs["reply_markup"].to_dict()["force_reply"] is True
    assert session.awaiting_title is True
    assert session.prompt_msg_id == 300


def test_title_button_without_photos_hints():
    reset_session(15)
    with mock.patch("app.bot.bot.answer_callback_query") as answer, mock.patch("app.bot.bot.send_message") as send:
        cb_title(_callback(15, "p:title"))
    send.assert_not_called()
    assert "фото" in answer.call_args.kwargs["text"]


def test_answer_to_title_prompt_starts_build():
    reset_session(16)
    session = get_session(16)
    session.photos = ["a", "b"]
    session.awaiting_title = True
    session.prompt_msg_id = 300
    with mock.patch("app.bot.handlers.submit_job") as submit, mock.patch("app.bot.bot.delete_message") as delete:
        handle_text(_message(16, text="Такса парк", message_id=301))
    submit.assert_called_once()
    task, chat_id, title, file_ids = submit.call_args.args[:4]
    assert task is handlers._build_task
    assert (chat_id, title, file_ids) == (16, "Такса парк", ["a", "b"])
    assert (16, 300) in [call.args for call in delete.call_args_list], "запрос заголовка удалён"


# --- Сборка ---


def test_build_without_title_has_no_header():
    reset_session(17)
    session = get_session(17)
    session.photos = ["a"]
    with mock.patch("app.bot.handlers.submit_job") as submit:
        cb_build(_callback(17, "p:build"))
    assert submit.call_args.args[2] == "", "без заголовка PDF собирается без шапки"


def test_build_submits_single_job_and_clears_session():
    reset_session(18)
    session = get_session(18)
    session.photos = ["a", "b"]
    session.title = "Отчёт"
    session.panel_msg_id = 130
    with mock.patch("app.bot.handlers.submit_job") as submit:
        cb_build(_callback(18, "p:build", message_id=130))
        cb_build(_callback(18, "p:build", message_id=130))
    submit.assert_called_once()
    assert session.photos == []
    assert session.building is True


def test_build_without_photos_is_refused():
    reset_session(19)
    with mock.patch("app.bot.bot.answer_callback_query") as answer, mock.patch(
        "app.bot.handlers.submit_job"
    ) as submit:
        cb_build(_callback(19, "p:build"))
    submit.assert_not_called()
    assert "фото" in answer.call_args.kwargs["text"]


def test_failing_answer_callback_does_not_hang_chat():
    """КРИТИЧНО (v3.3): «query is too old» раньше прерывал хендлер — чат зависал «в сборке»."""
    reset_session(20)
    session = get_session(20)
    session.photos = ["a"]
    with (
        mock.patch("app.bot.bot.answer_callback_query", side_effect=RuntimeError("query is too old")),
        mock.patch("app.bot.handlers.submit_job") as submit,
    ):
        cb_build(_callback(20, "p:build"))
    submit.assert_called_once()


def test_stale_building_flag_does_not_block():
    reset_session(21)
    session = get_session(21)
    session.photos = ["a"]
    mark_building(session, True)
    session.building_since = time.time() - 3600
    with mock.patch("app.bot.handlers.submit_job") as submit:
        cb_build(_callback(21, "p:build"))
    submit.assert_called_once()


def test_failed_submit_restores_photos_and_unlocks():
    reset_session(22)
    session = get_session(22)
    session.photos = ["a", "b"]
    with mock.patch("app.bot.handlers.submit_job", side_effect=RuntimeError("boom")):
        cb_build(_callback(22, "p:build"))
    assert session.photos == ["a", "b"]
    assert session.building is False


def test_reset_unlocks_and_keeps_same_session_object():
    """Сброс — на месте: таймеры и задачи не пишут в «другую сессию»."""
    reset_session(23)
    session = get_session(23)
    session.photos = ["a"]
    mark_building(session, True)
    cb_reset(_callback(23, "p:reset"))
    assert get_session(23) is session
    assert session.photos == []
    assert session.building is False


def test_cancel_clears_session_and_panel():
    reset_session(24)
    session = get_session(24)
    session.photos = ["a"]
    session.panel_msg_id = 150
    with mock.patch("app.bot.bot.delete_message") as delete:
        cmd_cancel(_message(24, message_id=151))
    assert session.photos == []
    assert session.panel_msg_id is None
    delete.assert_any_call(24, 150)


# --- Кнопки под готовым PDF ---


def _buttons(markup):
    return [(button.text, button.callback_data) for row in markup.keyboard for button in row]


def test_result_keyboard_shows_next_layout():
    """«▦ N на стр.» показывает следующую раскладку: 1 → 2 → 4 → 1."""
    assert _buttons(result_keyboard("j", False, 1))[:2] == [("🔁 В цвете", "r:j:c:1"), ("▦ 2 на стр.", "r:j:l:2")]
    assert _buttons(result_keyboard("j", True, 2))[:2] == [("🔁 В Ч/Б", "r:j:c:0"), ("▦ 4 на стр.", "r:j:l:4")]
    assert _buttons(result_keyboard("j", False, 4))[1] == ("▦ 1 на стр.", "r:j:l:1")


def test_rebuild_callback_uses_target_from_button():
    reset_session(25)
    registry.add(
        JobRecord(job_id="job-25", chat_id=25, title="Т", source="chat", opts=PdfOpts(color=True, per_page=2))
    )
    with mock.patch("app.bot.handlers.submit_job") as submit:
        cb_rebuild(_callback(25, "r:job-25:l:4", message_id=500))
    opts = submit.call_args.args[3]
    assert (opts.per_page, opts.color) == (4, True)


def test_expired_rebuild_callback_is_handled():
    with mock.patch("app.bot.bot.answer_callback_query") as answer:
        cb_rebuild(_callback(26, "r:missing:c:1", message_id=160))
    assert "устарел" in answer.call_args.kwargs["text"]


def test_rebuild_keeps_document_and_single_job():
    """FIX-4: пересборка не удаляет исходный PDF, статус — отдельное сообщение."""
    reset_session(27)
    job_id = "job-27"
    registry.add(JobRecord(job_id=job_id, chat_id=27, title="Тест", source="chat", opts=PdfOpts(color=True)))
    doc_message_id = 500
    call = _callback(27, f"r:{job_id}:c:0", message_id=doc_message_id)
    with (
        mock.patch("app.bot.bot.send_message", return_value=mock.Mock(message_id=600)) as send,
        mock.patch("app.bot.handlers.submit_job") as submit,
    ):
        cb_rebuild(call)
        cb_rebuild(call)
    assert submit.call_count == 1
    assert any("Пересобираю" in c.args[1] for c in send.call_args_list)

    ok_result = BuildResult(ok=True, pdf=b"%PDF-fake", pages=1, photos=1, job_id=job_id, prepared_paths=[])
    with (
        mock.patch("app.bot.handlers.rebuild", return_value=ok_result),
        mock.patch("app.bot.handlers.send_result") as send_result,
        mock.patch("app.bot.bot.delete_message") as delete,
    ):
        handlers._rebuild_task(27, job_id, PdfOpts(color=False), 600)
    deleted = [c.args[1] for c in delete.call_args_list]
    assert 600 in deleted and doc_message_id not in deleted
    assert send_result.call_args.args[3].color is False
    assert get_session(27).building is False


def test_rebuild_error_edits_status_not_document():
    reset_session(28)
    registry.add(JobRecord(job_id="job-28", chat_id=28, title="Т", source="chat", opts=PdfOpts()))
    failed = BuildResult(ok=False, error="nope", job_id="job-28")
    with (
        mock.patch("app.bot.handlers.rebuild", return_value=failed),
        mock.patch("app.bot.bot.edit_message_text") as edit,
    ):
        handlers._rebuild_task(28, "job-28", PdfOpts(color=True), 700)
    assert 700 in [c.kwargs.get("message_id") for c in edit.call_args_list]
    assert get_session(28).building is False


# --- Повтор ---


def test_retry_callback_runs_full_build_from_sources():
    reset_session(29)
    registry.add(
        JobRecord(
            job_id="job-29",
            chat_id=29,
            title="Отчёт",
            source="chat",
            opts=PdfOpts(color=True),
            source_file_ids=["a", "b"],
        )
    )
    with mock.patch("app.bot.handlers.submit_job") as submit:
        handlers.cb_retry(_callback(29, "retry:job-29", message_id=900))
    task_fn, chat_id_arg, job_id_arg, status_arg = submit.call_args.args
    assert (task_fn, chat_id_arg, job_id_arg, status_arg) == (handlers._retry_task, 29, "job-29", 900)

    ok_result = BuildResult(ok=True, pdf=b"%PDF-fake", pages=1, photos=2, job_id="new-job", prepared_paths=[])
    with (
        mock.patch("app.bot.handlers.run_build", return_value=ok_result) as run_mock,
        mock.patch("app.bot.handlers.send_result"),
        mock.patch("app.bot.bot.delete_message") as delete,
    ):
        handlers._retry_task(29, "job-29", 900)
    assert run_mock.call_args.kwargs.get("file_ids") == ["a", "b"]
    assert [c.args[1] for c in delete.call_args_list] == [900]
    assert get_session(29).building is False


def test_retry_callback_expired_record():
    with mock.patch("app.bot.bot.answer_callback_query") as answer:
        handlers.cb_retry(_callback(30, "retry:missing", message_id=910))
    assert "устарел" in answer.call_args.kwargs["text"]


# --- Команды ---


def test_unknown_command_is_not_a_title():
    reset_session(31)
    session = get_session(31)
    session.photos = ["a"]
    with mock.patch("app.bot.bot.send_message") as send:
        handle_text(_message(31, text="/foo", message_id=801))
    assert session.title is None
    assert "/help" in send.call_args[0][1]
