"""Временное хранилище задач.

Корень: ``/tmp/tg_generator`` (или ``STORAGE_ROOT``). Внутри — каталог
``jobs/<job_id>/`` с исходниками и подготовленными JPEG. Устаревшие задачи
старше 24 ч удаляет :func:`cleanup_jobs`.

Если каталог недоступен (права, read-only ФС) — переключаемся на
``tempfile.gettempdir()``: процесс обязан стартовать и работать (FIX-9).
"""

import logging
import os
import shutil
import tempfile
import time

from app.config import JOB_TTL_SECONDS, JOBS_DIR

logger = logging.getLogger("tg_generator.storage")


def ensure_layout() -> str:
    """Создаёт каталоги для задач, если их ещё нет. Возвращает путь к jobs.

    При ``PermissionError``/``OSError`` логирует ошибку и переключается
    на временный каталог пользователя — сервис не должен падать на
    старте из-за прав на смонтированный volume (FIX-9).
    """
    global JOBS_DIR
    try:
        os.makedirs(JOBS_DIR, exist_ok=True)
    except OSError as exc:
        # Имя отличается от основного: в контейнере gettempdir() == /tmp, и фолбэк
        # /tmp/tg_generator/jobs совпадал с недоступным каталогом (v3.2)
        fallback = os.path.join(tempfile.gettempdir(), f"tg_generator_fallback_{os.getuid()}", "jobs")
        logger.error(
            "Cannot create jobs dir %s (%s). Falling back to %s",
            JOBS_DIR,
            exc,
            fallback,
        )
        JOBS_DIR = fallback
        os.makedirs(JOBS_DIR, exist_ok=True)
    return JOBS_DIR


def job_dir(job_id: str) -> str:
    """Возвращает каталог задачи (не создавая его)."""
    return os.path.join(JOBS_DIR, job_id)


def create_job_dir(job_id: str) -> str:
    """Создаёт каталог задачи и возвращает путь."""
    path = job_dir(job_id)
    os.makedirs(path, exist_ok=True)
    return path


def remove_job(job_id: str) -> None:
    """Удаляет каталог задачи."""
    shutil.rmtree(job_dir(job_id), ignore_errors=True)


def cleanup_jobs(now: float | None = None) -> int:
    """Удаляет задачи старше TTL. Возвращает количество удалённых."""
    now = time.time() if now is None else now
    removed = 0
    if not os.path.isdir(JOBS_DIR):
        return 0
    for name in os.listdir(JOBS_DIR):
        path = os.path.join(JOBS_DIR, name)
        try:
            if now - os.path.getmtime(path) > JOB_TTL_SECONDS:
                shutil.rmtree(path, ignore_errors=True)
                removed += 1
        except OSError:
            continue
    return removed
