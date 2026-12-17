"""Одноразовый скрипт M1: переписывает кодную часть app/api/webapp.py, сохраняя HTML."""


PATH = "/home/z/my-project/app/api/webapp.py"
src = open(PATH, encoding="utf-8").read()
start = src.index('_LEGACY_APP_HTML = """') + len('_LEGACY_APP_HTML = """')
end = src.index('"""\n\n\ndef register_routes', start)
html = src[start:end]

module = '''"""HTTP-API Mini App и выдача Legacy-HTML (до M4).

``/app`` отдаёт прежний HTML-интерфейс, встроенный в Python. На этапе M4
его заменяет собранный Vite бандл из ``web/dist``.
"""

import html as html_lib
import logging
import os
import uuid
from typing import List

from fastapi import BackgroundTasks, File, Form, UploadFile
from fastapi.responses import HTMLResponse

from app.bot import bot
from app.bot.sessions import reset_session
from app.bot.texts import (
    API_ACCESS_DENIED,
    API_FILE_TOO_LARGE,
    API_NO_FILES,
    API_TOO_MANY_FILES,
    API_UPLOAD_FAILED,
    PLACEHOLDER,
    PLACEHOLDER_FAILED,
)
from app.config import ALLOWED_USERS, MAX_FILE_BYTES, MAX_PHOTOS
from app.services.jobs import run_build, submit_job
from app.services.pdf import PdfOptions
from app.storage import create_job_dir, remove_job

logger = logging.getLogger("tg_generator.api")

_LEGACY_APP_HTML = """''' + html + '''"""


def register_routes(app):
    """Регистрирует маршруты Mini App на переданном приложении FastAPI."""

    @app.get("/app", response_class=HTMLResponse)
    async def get_mini_app():
        """Отдаёт интерфейс Mini App с редактором Cropper.js."""
        return HTMLResponse(content=_LEGACY_APP_HTML)

    @app.post("/api/generate_webapp")
    async def generate_webapp_endpoint(
        background_tasks: BackgroundTasks,
        chat_id: int = Form(...),
        caption: str = Form(...),
        is_color: bool = Form(...),
        per_page: int = Form(DEFAULT_PER_PAGE),
        page_numbers: bool = Form(True),
        date_in_footer: bool = Form(False),
        files: List[UploadFile] = File(...),
    ):
        """Принимает файлы и мгновенно отвечает клиенту, генерируя PDF в фоне."""
        logger.info(
            "Mini App /api/generate_webapp called for chat %s with %d files",
            chat_id,
            len(files),
        )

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
                path = os.path.join(job_dir, f"src_{index:03d}.jpg")
                with open(path, "wb") as handle:
                    handle.write(data)
                paths.append(path)
        except ValueError as exc:
            remove_job(job_id)
            return {"success": False, "error": str(exc)}
        except Exception as exc:  # noqa: BLE001
            logger.error("Failed to write uploaded files: %s", exc)
            remove_job(job_id)
            return {"success": False, "error": API_UPLOAD_FAILED}

        placeholder_id = None
        try:
            placeholder_msg = bot.send_message(
                chat_id, PLACEHOLDER.format(caption=html_lib.escape(caption)), parse_mode="HTML"
            )
            placeholder_id = placeholder_msg.message_id
        except Exception as exc:  # noqa: BLE001
            logger.error("Failed to send placeholder message: %s", exc)

        opts = PdfOptions(
            color=is_color,
            per_page=per_page if per_page in (1, 2, 4) else DEFAULT_PER_PAGE,
            page_numbers=page_numbers,
            date_in_footer=date_in_footer,
        )
        submit_job(_build_webapp_job, chat_id, job_id, caption, opts, paths, placeholder_id)

        # Чат-сессия больше не нужна: отчёт собран из конструктора.
        reset_session(chat_id)
        return {"success": True, "job_id": job_id}


def _build_webapp_job(
    chat_id: int,
    job_id: str,
    caption: str,
    opts: PdfOptions,
    paths: list[str],
    placeholder_id: int | None,
) -> None:
    """Фоновая сборка отчёта из Mini App."""
    result = run_build(chat_id, caption, local_paths=paths, opts=opts)
    if placeholder_id:
        try:
            if result.ok:
                bot.delete_message(chat_id, placeholder_id)
            else:
                bot.edit_message_text(
                    chat_id=chat_id,
                    message_id=placeholder_id,
                    text=PLACEHOLDER_FAILED.format(caption=html_lib.escape(caption)),
                    parse_mode="HTML",
                )
        except Exception:  # noqa: BLE001
            pass
'''

module = module.replace("MAX_FILE_MB)", "MAX_FILE_MB)")
module = module.replace("from app.config import ALLOWED_USERS, MAX_FILE_BYTES, MAX_PHOTOS",
                        "from app.config import ALLOWED_USERS, DEFAULT_PER_PAGE, MAX_FILE_BYTES, MAX_FILE_MB, MAX_PHOTOS")

open(PATH, "w", encoding="utf-8").write(module)
print("rewritten", PATH)
