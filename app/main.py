"""Точка входа FastAPI: lifespan (webhook/polling), роуты, статика Mini App."""

import logging
import threading
from contextlib import asynccontextmanager

import telebot.types as types
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request

from app.api.webapp import register_routes
from app.bot import (
    bot,
    handlers,  # noqa: F401  (регистрация хендлеров)
)
from app.bot.sessions import cleanup_expired
from app.config import RENDER_EXTERNAL_URL, USE_POLLING
from app.services.jobs import registry
from app.services.pdf_editor import cleanup_pdf_edits
from app.storage import cleanup_jobs, ensure_layout

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("tg_generator.main")


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Запускает бота (webhook или polling) и готовит хранилище."""
    ensure_layout()
    cleanup_jobs()

    if USE_POLLING:
        logger.info("Starting bot in local polling mode (no ports exposed)...")
        bot.remove_webhook()
        threading.Thread(target=bot.infinity_polling, daemon=True).start()
    elif RENDER_EXTERNAL_URL:
        webhook_url = f"{RENDER_EXTERNAL_URL}/webhook"
        logger.info("Setting Telegram webhook to: %s", webhook_url)
        bot.remove_webhook()
        bot.set_webhook(url=webhook_url)
    else:
        logger.warning("Neither USE_POLLING nor RENDER_EXTERNAL_URL is set.")

    handlers.setup_bot_menu()

    stop = threading.Event()

    def housekeeping() -> None:
        """Часовая уборка /tmp/tg_generator/jobs и устаревших сессий."""
        while not stop.wait(3600):
            try:
                removed_jobs = cleanup_jobs()
                removed_sessions = cleanup_expired()
                removed_records = registry.cleanup()
                removed_pdf_edits = cleanup_pdf_edits()
                if removed_jobs or removed_sessions or removed_records or removed_pdf_edits:
                    logger.info(
                        "Cleanup: jobs=%d sessions=%d records=%d pdf_editors=%d",
                        removed_jobs,
                        removed_sessions,
                        removed_records,
                        removed_pdf_edits,
                    )
            except Exception:  # noqa: BLE001 - уборка не должна ронять процесс
                logger.exception("Cleanup failed")

    threading.Thread(target=housekeeping, daemon=True, name="housekeeping").start()
    yield
    stop.set()


app = FastAPI(lifespan=lifespan)
register_routes(app)


@app.post("/webhook")
async def telegram_webhook(request: Request, background_tasks: BackgroundTasks):
    """Принимает апдейты Telegram.

    Ответ ``200`` уходит сразу, обработка апдейта выполняется в фоне и не
    блокирует event loop: пока собирается PDF, вебхук продолжает отвечать.
    """
    if request.headers.get("Content-Type") != "application/json":
        raise HTTPException(status_code=403, detail="Invalid Content-Type")

    json_str = await request.body()
    try:
        update = types.Update.de_json(json_str.decode("utf-8"))
    except Exception:  # noqa: BLE001 - битый апдейт не должен ронять вебхук
        logger.exception("Malformed Telegram update received")
        return {"status": "ok"}
    if update is not None:
        background_tasks.add_task(bot.process_new_updates, [update])
    return {"status": "ok"}


@app.get("/healthz")
def healthz():
    """Проверка здоровья для Docker HEALTHCHECK."""
    return {"ok": True}


@app.get("/")
def read_root():
    """Проверка, что сервис жив."""
    return {"status": "running", "message": "Bot is active."}
