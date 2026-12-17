"""Конфигурация приложения: чтение env и константы.

Имена переменных окружения менять нельзя (на них завязан деплой):
``TELEGRAM_BOT_TOKEN``, ``RENDER_EXTERNAL_URL``, ``USE_POLLING``,
``ALLOWED_USERS``, ``PORT``.
"""

import logging
import os
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger("tg_generator.config")

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
RENDER_EXTERNAL_URL = (os.getenv("RENDER_EXTERNAL_URL") or "").rstrip("/")
USE_POLLING = os.getenv("USE_POLLING", "False").strip().lower() == "true"
ALLOWED_USERS_RAW = os.getenv("ALLOWED_USERS", "")
PORT = int(os.getenv("PORT", "10000"))

if not BOT_TOKEN:
    raise ValueError("TELEGRAM_BOT_TOKEN environment variable is missing!")

# --- Белый список пользователей ---
ALLOWED_USERS: set[int] = set()
if ALLOWED_USERS_RAW:
    try:
        ALLOWED_USERS = {
            int(uid.strip())
            for uid in ALLOWED_USERS_RAW.split(",")
            if uid.strip().isdigit()
        }
        # Логируем только количество, без самих ID (M1.12).
        logger.info("Authorized users loaded: %d", len(ALLOWED_USERS))
    except Exception as exc:  # pragma: no cover - defensive
        logger.error("Error parsing ALLOWED_USERS environment variable: %s", exc)
else:
    logger.warning(
        "WARNING: ALLOWED_USERS environment variable is empty. Access is currently open to everyone!"
    )

# --- Лимиты (защита от OOM, не безопасность) ---
MAX_PHOTOS = 60
MAX_FILE_MB = 20
MAX_FILE_BYTES = MAX_FILE_MB * 1024 * 1024

# --- Режим по умолчанию ---
DEFAULT_COLOR = False  # Ч/Б по умолчанию для чата и Mini App
DEFAULT_PER_PAGE = 1
DEFAULT_PAGE_NUMBERS = False  # v3.3: номера страниц по умолчанию выключены
DEFAULT_DATE_IN_FOOTER = False

# --- Таймзона для имени файла и даты в колонтитуле ---
TZ = ZoneInfo(os.getenv("TZ_NAME", "Europe/Kyiv"))

# --- Каталог для задач (в контейнере /tmp не переживает рестарт) ---
STORAGE_ROOT = os.getenv("STORAGE_ROOT", "/tmp/tg_generator")
JOBS_DIR = os.path.join(STORAGE_ROOT, "jobs")
JOB_TTL_SECONDS = 24 * 60 * 60

# --- Параметры изображения для PDF ---
IMAGE_MAX_SIDE = 1600
IMAGE_JPEG_QUALITY = 80

# --- Публичный URL Mini App ---
APP_URL = f"{RENDER_EXTERNAL_URL}/app" if RENDER_EXTERNAL_URL else ""
