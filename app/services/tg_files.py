"""Работа с файлами Telegram.

Скачивание по ``file_id`` (а не по ``file_path``: тот живёт около часа),
параллельная загрузка, таймауты и повторные попытки.
"""

import logging
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor

import requests

from app.config import BOT_TOKEN

logger = logging.getLogger("tg_generator.tg_files")

TELEGRAM_FILE_URL = "https://api.telegram.org/file/bot{token}/{file_path}"
DOWNLOAD_WORKERS = 4
DOWNLOAD_TIMEOUT = (5, 30)  # (подключение, чтение)
DOWNLOAD_RETRIES = 2
RETRY_DELAY_SECONDS = 0.5

_session = requests.Session()


def download_file_from_telegram(file_path: str) -> bytes:
    """Скачивает файл по уже полученному ``file_path``."""
    url = TELEGRAM_FILE_URL.format(token=BOT_TOKEN, file_path=file_path)
    response = _session.get(url, timeout=DOWNLOAD_TIMEOUT)
    if response.status_code != 200:
        raise Exception(f"Failed to download image from Telegram: {response.status_code}")
    return response.content


def download_file_by_id(file_id: str, get_file_path: Callable[[str], str]) -> bytes:
    """Получает ``file_path`` по ``file_id`` и скачивает файл.

    ``get_file_path`` внедряется, чтобы не тянуть бота в сервисный слой
    (и чтобы тесты не ходили в сеть).
    """
    file_path = get_file_path(file_id)
    last_error: Exception | None = None
    for attempt in range(DOWNLOAD_RETRIES + 1):
        try:
            return download_file_from_telegram(file_path)
        except Exception as exc:  # noqa: BLE001 - нужен любой сбой сети
            last_error = exc
            logger.warning(
                "Download attempt %d/%d failed for %s: %s",
                attempt + 1,
                DOWNLOAD_RETRIES + 1,
                file_id,
                exc,
            )
            if attempt < DOWNLOAD_RETRIES:
                time.sleep(RETRY_DELAY_SECONDS)
    raise last_error if last_error else RuntimeError("download failed")


def download_many(
    file_ids: list[str],
    get_file_path: Callable[[str], str],
    max_workers: int = DOWNLOAD_WORKERS,
) -> list[bytes | None]:
    """Скачивает файлы параллельно, сохраняя порядок.

    Неудачные файлы возвращаются как ``None`` — отчёт собирается без них.

    Осторожно: копит ВСЕ сырые файлы в памяти (фото-документы до 20 МБ).
    Для больших партий использовать :func:`download_and_prepare`.
    """
    if not file_ids:
        return []
    results: list[bytes | None] = [None] * len(file_ids)
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {
            pool.submit(download_file_by_id, file_id, get_file_path): index
            for index, file_id in enumerate(file_ids)
        }
        for future, index in futures.items():
            try:
                results[index] = future.result()
            except Exception as exc:  # noqa: BLE001
                logger.error("Failed to download file_id %s: %s", file_ids[index], exc)
                results[index] = None
    return results


def download_and_prepare(
    file_ids: list[str],
    get_file_path: Callable[[str], str],
    process: Callable[[bytes], bytes],
    on_result: Callable[[int, bytes | None], None],
    max_workers: int = DOWNLOAD_WORKERS,
) -> None:
    """Скачивает параллельно и сразу готовит фото — потоково (FIX-8).

    Раньше ``download_many`` держал в памяти все сырые файлы разом
    (20 МБ × 60 → OOM на 512 МБ). Теперь каждый воркер: скачал → прогнал
    через ``process`` → отдал результат в ``on_result`` → отпустил сырые
    байты. В памяти одновременно не больше ``max_workers`` исходников.

    ``on_result(index, prepared | None)`` получает индекс исходного файла,
    поэтому порядок итоговых файлов задаётся индексом, а не временем
    завершения скачивания.
    """
    if not file_ids:
        return

    def work(index: int, file_id: str) -> None:
        try:
            blob = download_file_by_id(file_id, get_file_path)
        except Exception as exc:  # noqa: BLE001 - любой сбой сети
            logger.error("Failed to download file_id %s: %s", file_id, exc)
            on_result(index, None)
            return
        try:
            prepared = process(blob)
        except Exception as exc:  # noqa: BLE001 - битая картинка
            logger.warning("Skip broken image %s: %s", file_id, exc)
            prepared = None
        del blob  # сырые байты отпущены до следующей итерации воркера
        on_result(index, prepared)

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = [pool.submit(work, index, file_id) for index, file_id in enumerate(file_ids)]
        for future in futures:
            future.result()  # внутри work() исключения не покидают воркер


def first_existing(paths: Iterable[str | None]) -> list[str]:
    """Фильтрует список путей, оставляя существующие файлы."""
    import os

    return [path for path in paths if path and os.path.exists(path)]
