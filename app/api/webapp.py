"""HTTP-API Mini App и статика собранного Vite-бандла.

``/app`` отдаёт бандл из ``web/dist``. Легаси-HTML из v1 удалён (FIX-10):
если бандл не собран, эндпоинт честно отвечает 503 с подсказкой
«Mini App не собран: cd web && npm run build» вместо ретро-интерфейса.
"""

import html as html_lib
import json
import logging
import os
import re
import uuid
from urllib.parse import parse_qs

from fastapi import File, Form, Header, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, Response

from app.bot import bot
from app.bot.keyboards import retry_keyboard
from app.bot.sessions import chat_state_lock, get_session, reset_session
from app.bot.texts import (
    API_ACCESS_DENIED,
    API_FILE_TOO_LARGE,
    API_NO_FILES,
    API_TOO_MANY_FILES,
    API_UPLOAD_FAILED,
    PLACEHOLDER,
    PLACEHOLDER_FAILED,
    RESULT_TITLE_EMPTY,
)
from app.config import (
    ALLOWED_USERS,
    DEFAULT_COLOR,
    DEFAULT_DATE_IN_FOOTER,
    DEFAULT_PAGE_NUMBERS,
    DEFAULT_PER_PAGE,
    MAX_FILE_BYTES,
    MAX_FILE_MB,
    MAX_PHOTOS,
    TZ,
)
from app.services.images import prepare_image
from app.services.jobs import JobRecord, registry, run_build, send_result, submit_job
from app.services.pdf import PdfOptions
from app.services.tg_files import download_file_from_telegram
from app.storage import create_job_dir, remove_job

logger = logging.getLogger("tg_generator.api")

APP_NOT_BUILT_MESSAGE = "Mini App не собран: cd web && npm run build"
DIST_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "web", "dist"
)


def _pdf_editor_user(init_data: str | None) -> int | None:
    """Return the authenticated Mini App user ID for PDF editor requests."""
    if not init_data:
        return None
    from app.services.pdf_editor import verify_init_data

    try:
        user_id = int(json.loads(parse_qs(init_data)["user"][0])["id"])
    except (KeyError, ValueError, TypeError, json.JSONDecodeError):
        return None
    if (ALLOWED_USERS and user_id not in ALLOWED_USERS) or not verify_init_data(init_data, user_id):
        return None
    return user_id


def register_routes(app):
    """Регистрирует маршруты Mini App на переданном приложении FastAPI."""

    @app.get("/app", response_class=HTMLResponse)
    async def get_mini_app():
        """Отдаёт собранный Mini App (index.html всегда без кэша).

        Легаси-HTML удалён (FIX-10): без бандла — честный 503 с подсказкой.
        """
        index = os.path.join(DIST_DIR, "index.html")
        if not os.path.exists(index):
            logger.error("Mini App bundle is missing: %s", index)
            return HTMLResponse(
                status_code=503,
                content=APP_NOT_BUILT_MESSAGE,
                headers={"Cache-Control": "no-cache"},
            )
        with open(index, encoding="utf-8") as handle:
            return HTMLResponse(content=handle.read(), headers={"Cache-Control": "no-cache"})

    @app.get("/app/assets/{name}")
    async def mini_app_asset(name: str):
        """Отдаёт ассеты бандла с длинным кэшем."""
        if not re.fullmatch(r"[A-Za-z0-9._-]+", name):
            return Response(status_code=404)
        path = os.path.join(DIST_DIR, "assets", name)
        if not os.path.exists(path):
            return Response(status_code=404)
        media_type = "text/javascript" if name.endswith(".js") else "text/css"
        with open(path, "rb") as handle:
            return Response(
                content=handle.read(),
                media_type=media_type,
                headers={"Cache-Control": "public, max-age=31536000, immutable"},
            )

    @app.get("/app/fonts/{name}")
    async def mini_app_font(name: str):
        """Отдаёт встроенные шрифты предпросмотра с долгим кэшем."""
        if name != "DejaVuSans-Bold.ttf":
            return Response(status_code=404)
        path = os.path.join(DIST_DIR, "fonts", name)
        if not os.path.isfile(path):
            return Response(status_code=404)
        with open(path, "rb") as handle:
            return Response(
                content=handle.read(),
                media_type="font/ttf",
                headers={"Cache-Control": "public, max-age=31536000, immutable"},
            )

    @app.get("/api/me")
    def me(chat_id: int):
        """Доступ и дефолты для Mini App: отказ только по белому списку.

        Сетевые ошибки фронт отличает от отказа (``allowed: false``) —
        поэтому эндпоинт отвечает быстро и без исключений.
        """
        allowed = not ALLOWED_USERS or chat_id in ALLOWED_USERS
        if not allowed:
            logger.info("/api/me: chat %s is not allowed", chat_id)
        return {
            "allowed": allowed,
            "defaults": {
                "color": DEFAULT_COLOR,
                "per_page": DEFAULT_PER_PAGE,
                "page_numbers": DEFAULT_PAGE_NUMBERS,
                "date_in_footer": DEFAULT_DATE_IN_FOOTER,
                "timezone": TZ.key,
            },
        }

    @app.get("/api/chat_draft")
    def chat_draft(chat_id: int):
        """Фото текущей сессии чата — мост «чат → конструктор».

        Обычный ``def``: FastAPI выполняет его в threadpool и не держит
        event loop (FIX-7).
        """
        if ALLOWED_USERS and chat_id not in ALLOWED_USERS:
            return []
        session = get_session(chat_id)
        return [
            {"id": file_id, "thumb_url": f"/api/chat_photo/{file_id}?size=thumb"}
            for file_id in session.photos
        ]

    @app.get("/api/chat_session")
    def chat_session(chat_id: int):
        """Фото и заголовок сессии чата — для «Редактора» (v3.3: заголовок тоже переносится)."""
        if ALLOWED_USERS and chat_id not in ALLOWED_USERS:
            return {"title": "", "photos": []}
        session = get_session(chat_id)
        return {
            "title": session.title or "",
            "photos": [
                {"id": file_id, "thumb_url": f"/api/chat_photo/{file_id}?size=thumb"} for file_id in session.photos
            ],
        }

    @app.get("/api/chat_photo/{file_id}")
    def chat_photo(file_id: str, size: str = "thumb"):
        """Прокси к файлу Telegram: миниатюра или оригинал.

        Обычный ``def``: ``bot.get_file``, загрузка и PIL-ресайз —
        блокирующие, они уходят в threadpool и не вешают вебхук (FIX-7).
        """
        from app.bot import bot

        try:
            file_info = bot.get_file(file_id)
            data = download_file_from_telegram(file_info.file_path)
        except Exception as exc:  # noqa: BLE001
            logger.warning("chat_photo failed for %s: %s", file_id, exc)
            return Response(status_code=404)
        if size == "thumb":
            data = prepare_image(data, max_side=300)
        return Response(content=data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=600"})

    @app.get("/api/pdf_editor")
    def pdf_editor_info(chat_id: int, token: str, init_data: str | None = Header(None, alias="X-Telegram-Init-Data")):
        """Метаданные страниц PDF, доступные только исходному Telegram-чату."""
        from app.services.pdf_editor import page_count, pdf_session

        user_id = _pdf_editor_user(init_data)
        if user_id is None:
            return Response(status_code=403)
        with pdf_session(token, chat_id, user_id) as item:
            if not item:
                return Response(status_code=404)
            try:
                return {"pages": page_count(item[0])}
            except Exception as exc:  # noqa: BLE001
                logger.warning("Cannot inspect PDF editor document: %s", exc)
                return Response(status_code=422)

    @app.get("/api/pdf_editor/{page_index}")
    def pdf_editor_page(
        chat_id: int, token: str, page_index: int,
        init_data: str | None = Header(None, alias="X-Telegram-Init-Data"),
    ):
        """Миниатюра исходной страницы для визуального редактора."""
        from app.services.pdf_editor import pdf_session, render_page

        user_id = _pdf_editor_user(init_data)
        if user_id is None:
            return Response(status_code=403)
        with pdf_session(token, chat_id, user_id) as item:
            if not item:
                return Response(status_code=404)
            try:
                return Response(
                    render_page(item[0], page_index),
                    media_type="image/jpeg",
                    headers={"Cache-Control": "private, max-age=300"},
                )
            except (IndexError, ValueError):
                return Response(status_code=404)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Cannot render PDF page: %s", exc)
                return Response(status_code=422)

    @app.post("/api/pdf_editor/finish")
    def pdf_editor_finish(
        chat_id: int = Form(...), token: str = Form(...), pages: str = Form(...),
        init_data: str | None = Header(None, alias="X-Telegram-Init-Data"),
    ):
        """Собирает и отправляет выбранные страницы в исходный чат."""
        from app.services.pdf_editor import export_pdf

        user_id = _pdf_editor_user(init_data)
        if user_id is None:
            return {"success": False, "error": API_ACCESS_DENIED}
        try:
            order = json.loads(pages)
            if not isinstance(order, list):
                raise ValueError("invalid page list")
            export_pdf(token, chat_id, user_id, order)
            return {"success": True}
        except FileNotFoundError:
            return {"success": False, "error": "Редактор устарел. Отправьте PDF ещё раз."}
        except Exception:  # noqa: BLE001
            logger.exception("PDF page editing failed for chat %s", chat_id)
            return {"success": False, "error": "Не удалось сформировать PDF. Попробуйте ещё раз."}

    @app.post("/api/generate_webapp")
    async def generate_webapp_endpoint(
        chat_id: int = Form(...),
        caption: str = Form(""),  # пусто — PDF без шапки
        is_color: bool = Form(...),
        per_page: int = Form(DEFAULT_PER_PAGE),
        page_numbers: bool = Form(DEFAULT_PAGE_NUMBERS),
        date_in_footer: bool = Form(DEFAULT_DATE_IN_FOOTER),
        from_chat: bool = Form(False),
        files: list[UploadFile] = File(...),
    ):
        """Принимает файлы и мгновенно отвечает клиенту, генерируя PDF в фоне."""
        logger.info(
            "Mini App /api/generate_webapp called for chat %s with %d files",
            chat_id,
            len(files),
        )

        caption = caption.strip()
        if ALLOWED_USERS and chat_id not in ALLOWED_USERS:
            logger.warning("Unauthorized WebApp API attempt by chat_id %s", chat_id)
            return {"success": False, "error": API_ACCESS_DENIED}

        if not files:
            return {"success": False, "error": API_NO_FILES}
        if len(files) > MAX_PHOTOS:
            return {"success": False, "error": API_TOO_MANY_FILES.format(limit=MAX_PHOTOS)}

        job_id = uuid.uuid4().hex
        job_dir = create_job_dir(job_id)
        paths: list[str] = []
        try:
            for index, upload in enumerate(files):
                data = await upload.read()
                if len(data) > MAX_FILE_BYTES:
                    raise ValueError(API_FILE_TOO_LARGE.format(name=upload.filename or "", limit=MAX_FILE_MB))
                # Запись на диск — блокирующая: в threadpool (FIX-7)
                paths.append(await run_in_threadpool(_write_upload, job_dir, index, data))
        except ValueError as exc:
            await run_in_threadpool(remove_job, job_id)
            return {"success": False, "error": str(exc)}
        except Exception as exc:  # noqa: BLE001
            logger.error("Failed to write uploaded files: %s", exc)
            await run_in_threadpool(remove_job, job_id)
            return {"success": False, "error": API_UPLOAD_FAILED}

        # bot.send_message — блокирующий сетевой вызов: в threadpool (FIX-7)
        placeholder_id = await run_in_threadpool(_send_placeholder, chat_id, caption)

        opts = PdfOptions(
            color=is_color,
            per_page=per_page if per_page in (1, 2, 4) else DEFAULT_PER_PAGE,
            page_numbers=page_numbers,
            date_in_footer=date_in_footer,
        )
        submit_job(_build_webapp_job, chat_id, job_id, caption, opts, paths, placeholder_id)

        # Мост «чат → конструктор» (FIX-6): фото чата забраны в редактор — сессию
        # и панель чата убираем. Только если редактор открыт из чата (v3.3).
        if from_chat:
            await run_in_threadpool(_finalize_chat_bridge, chat_id)
        return {"success": True, "job_id": job_id}


def _write_upload(job_dir: str, index: int, data: bytes) -> str:
    """Сохраняет один загруженный файл в каталог задачи (threadpool, FIX-7)."""
    path = os.path.join(job_dir, f"src_{index:03d}.jpg")
    with open(path, "wb") as handle:
        handle.write(data)
    return path


def _send_placeholder(chat_id: int, caption: str) -> int | None:
    """Отправляет плейсхолдер «⏳ Документ формируется» (threadpool, FIX-7)."""
    try:
        message = bot.send_message(
            chat_id, PLACEHOLDER.format(caption=html_lib.escape(caption or RESULT_TITLE_EMPTY)), parse_mode="HTML"
        )
        return message.message_id
    except Exception:  # noqa: BLE001
        logger.error("Failed to send placeholder message to %s", chat_id, exc_info=True)
        return None


def _finalize_chat_bridge(chat_id: int) -> None:
    """Сбрасывает сессию чата и удаляет его панель после отправки из Mini App (FIX-6)."""
    with chat_state_lock(chat_id):
        session = get_session(chat_id)
        message_ids = [session.panel_msg_id, session.prompt_msg_id]
        reset_session(chat_id)
    for message_id in message_ids:
        if not message_id:
            continue
        try:
            bot.delete_message(chat_id, message_id)
        except Exception:  # noqa: BLE001
            logger.debug("Cannot delete panel message for chat %s", chat_id, exc_info=True)


def _build_webapp_job(
    chat_id: int,
    job_id: str,
    caption: str,
    opts: PdfOptions,
    paths: list[str],
    placeholder_id: int | None,
) -> None:
    """Фоновая сборка отчёта из Mini App.

    Исход всегда виден в чате: успех — документ и удалённый «⏳»; ошибка сборки
    или отправки — «❌» с кнопкой «Повторить» (v3.1: раньше сбой ``send_result``
    оставлял «⏳ формируется» навсегда).
    """
    result = run_build(chat_id, caption, local_paths=paths, opts=opts, job_id=job_id, source="webapp")
    sent = False
    if result.ok:
        registry.add(
            JobRecord(
                job_id=result.job_id,
                chat_id=chat_id,
                title=caption,
                source="webapp",
                opts=opts,
                prepared_paths=result.prepared_paths,
                skipped=result.skipped,
                source_paths=list(paths),
            )
        )
        try:
            send_result(chat_id, caption, result, opts)
            sent = True
        except Exception:  # noqa: BLE001 - сеть/Telegram: сообщаем пользователю ниже
            logger.exception("Cannot send webapp result to chat %s", chat_id)

    if sent:
        if placeholder_id:
            try:
                bot.delete_message(chat_id, placeholder_id)
            except Exception:  # noqa: BLE001
                logger.debug("Cannot delete placeholder in chat %s", chat_id, exc_info=True)
        return

    text = PLACEHOLDER_FAILED.format(caption=html_lib.escape(caption or RESULT_TITLE_EMPTY))
    # «Повторить» — только если запись с исходниками жива: мёртвых кнопок нет
    markup = retry_keyboard(result.job_id) if result.job_id and registry.get(result.job_id) else None
    try:
        if placeholder_id:
            bot.edit_message_text(
                chat_id=chat_id,
                message_id=placeholder_id,
                text=text,
                parse_mode="HTML",
                reply_markup=markup,
            )
        else:
            bot.send_message(chat_id, text, parse_mode="HTML", reply_markup=markup)
    except Exception:  # noqa: BLE001
        logger.warning("Cannot report webapp failure to chat %s", chat_id, exc_info=True)
