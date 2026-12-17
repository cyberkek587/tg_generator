"""Одноразовый скрипт M0: выносит HTML мини-аппа из pdf_service.py в app/api/webapp.py."""


SRC = "/home/z/my-project/pdf_service.py"
DST = "/home/z/my-project/app/api/webapp.py"

src = open(SRC, encoding="utf-8").read()
start = src.index('    html_content = """') + len('    html_content = """')
end = src.index('    """\n    return html_content', start)
html = src[start:end]
assert "<!DOCTYPE html>" in html

header = '''"""HTTP-API Mini App и выдача Legacy-HTML (до M4).

``/app`` отдаёт прежний HTML-интерфейс, встроенный в Python. На этапе M4
его заменяет собранный Vite бандл из ``web/dist``.
"""

import logging
import os
import uuid
from typing import List

from fastapi import BackgroundTasks, File, Form, UploadFile
from fastapi.responses import HTMLResponse

from app.bot import bot
from app.bot.sessions import new_session, user_sessions  # noqa: F401  (совместимость)
from app.bot.texts import API_ACCESS_DENIED, API_UPLOAD_FAILED, PLACEHOLDER
from app.config import ALLOWED_USERS, MAX_PHOTOS
from app.services.pdf import background_pdf_generation

logger = logging.getLogger("tg_generator.api")

'''

footer = '''

@app_get = None  # заменяется ниже
'''

# Собираем модуль без декоратора @app.get, чтобы не терять порядок импортов.
module = header + '_LEGACY_APP_HTML = """' + html + '"""\n'

module += '''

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

        temp_paths = []
        temp_dir = os.getenv("TMPDIR", "/tmp")
        try:
            for upload_file in files:
                unique_filename = f"upload_{uuid.uuid4().hex}.jpg"
                temp_path = os.path.join(temp_dir, unique_filename)
                with open(temp_path, "wb") as handle:
                    handle.write(upload_file.file.read())
                temp_paths.append(temp_path)
        except Exception as exc:
            logger.error("Failed to write uploaded files to temporary storage: %s", exc)
            for path in temp_paths:
                try:
                    if os.path.exists(path):
                        os.remove(path)
                except Exception:
                    pass
            return {"success": False, "error": API_UPLOAD_FAILED}

        placeholder_id = None
        try:
            placeholder_msg = bot.send_message(
                chat_id, PLACEHOLDER.format(caption=caption), parse_mode="Markdown"
            )
            placeholder_id = placeholder_msg.message_id
        except Exception as exc:
            logger.error("Failed to send placeholder message: %s", exc)

        background_tasks.add_task(
            background_pdf_generation,
            chat_id=chat_id,
            caption=caption,
            is_color=is_color,
            temp_paths=temp_paths,
            placeholder_id=placeholder_id,
        )

        if chat_id in user_sessions:
            user_sessions[chat_id] = new_session()

        return {"success": True}
'''

open(DST, "w", encoding="utf-8").write(module)
print("written", DST, len(module))
