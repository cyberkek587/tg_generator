"""Одна очередь генерации PDF.

``ThreadPoolExecutor(max_workers=1)``: в памяти процесса одновременно
идёт только одна сборка, поэтому пиковое потребление предсказуемо.
Очередь общая для чата и Mini App.

После сборки параметры задачи (пути к подготовленным JPEG, заголовок и
настройки) остаются в реестре 24 ч: кнопки «🔁 В цвете» / «▦ 2 на стр.»
пересобирают документ без повторной загрузки фото.
"""

from __future__ import annotations

import html
import logging
import os
import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from app.bot.keyboards import result_keyboard
from app.bot.sessions import end_build, try_begin_build
from app.bot.texts import RESULT_CAPTION, RESULT_CAPTION_SKIPPED, RESULT_TITLE_EMPTY
from app.config import IMAGE_JPEG_QUALITY, IMAGE_MAX_SIDE
from app.services.images import prepare_image
from app.services.naming import get_safe_filename
from app.services.pdf import PdfOptions, build_document, build_pdf, send_document
from app.storage import create_job_dir, remove_job

logger = logging.getLogger("tg_generator.jobs")

_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pdf-job")


def submit_job(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Future:
    """Ставит задачу в общую очередь сборки."""
    return _executor.submit(fn, *args, **kwargs)


def pending_jobs() -> int:
    """Количество задач в очереди (без выполняемой)."""
    return getattr(_executor, "_work_queue", None).qsize() if hasattr(_executor, "_work_queue") else 0


@dataclass
class BuildResult:
    """Итог сборки одного отчёта."""

    ok: bool
    pdf: bytes | None = None
    pages: int = 0
    photos: int = 0
    skipped: int = 0
    seconds: float = 0.0
    error: str | None = None
    job_id: str = ""
    prepared_paths: list[str] = field(default_factory=list)


ProgressFn = Callable[[int, int], None]


def _prepare_and_store(job_dir: str, index: int, blob: bytes, prepared: list[bytes], paths: list[str]) -> None:
    """Готовит одно фото и складывает его в каталог задачи."""
    jpeg = prepare_image(blob, max_side=IMAGE_MAX_SIDE, quality=IMAGE_JPEG_QUALITY)
    path = os.path.join(job_dir, f"img_{index:03d}.jpg")
    with open(path, "wb") as handle:
        handle.write(jpeg)
    prepared.append(jpeg)
    paths.append(path)


def run_build(
    chat_id: int,
    title: str,
    file_ids: list[str] | None = None,
    local_paths: list[str] | None = None,
    opts: PdfOptions | None = None,
    progress: ProgressFn | None = None,
    job_id: str | None = None,
    source: str = "chat",
) -> BuildResult:
    """Собирает PDF (без отправки) и возвращает готовые байты.

    Источник фото — либо ``file_id`` из Telegram, либо локальные пути
    (Mini App). Фото обрабатываются по одному, чтобы не держать в памяти
    все декодированные изображения. Подготовленные JPEG сохраняются в
    каталог задачи — они нужны для пересборки без повторной загрузки.
    """
    started = time.monotonic()
    opts = opts or PdfOptions()
    job_id = job_id or uuid.uuid4().hex
    source_count = len(file_ids or []) + len(local_paths or [])
    job_dir = create_job_dir(job_id)

    if not try_begin_build(chat_id):
        remove_job(job_id)
        return BuildResult(ok=False, error="busy", seconds=time.monotonic() - started)

    try:
        prepared: list[bytes] = []
        prepared_paths: list[str] = []
        skipped = 0
        state_lock = threading.Lock()

        if file_ids:
            from app.bot import bot  # локальный импорт: без цикла на старте
            from app.services.tg_files import DOWNLOAD_WORKERS, download_and_prepare

            def get_path(file_id: str) -> str:
                return bot.get_file(file_id).file_path

            def process(blob: bytes) -> bytes:
                return prepare_image(blob, max_side=IMAGE_MAX_SIDE, quality=IMAGE_JPEG_QUALITY)

            # Слоты по индексам: файлы приходят не по порядку, а PDF обязан
            # сохранять порядок исходных фото.
            slots: list[bytes | None] = [None] * len(file_ids)

            def on_result(index: int, prepared_blob: bytes | None) -> None:
                """Готовый JPEG сразу уходит на диск (FIX-8)."""
                nonlocal skipped
                with state_lock:
                    if prepared_blob is None:
                        skipped += 1
                    else:
                        slots[index] = prepared_blob
                        path = os.path.join(job_dir, f"img_{index:03d}.jpg")
                        with open(path, "wb") as handle:
                            handle.write(prepared_blob)
                    if progress:
                        progress(done_count(), source_count)

            def done_count() -> int:
                return sum(1 for slot in slots if slot is not None) + skipped

            # Потоковая обработка: в памяти не больше DOWNLOAD_WORKERS сырых
            # файлов, каждый сразу готовится и уходит на диск (FIX-8).
            download_and_prepare(file_ids, get_path, process, on_result, max_workers=DOWNLOAD_WORKERS)

            # Итоговый порядок = порядок file_ids: собираем по индексам
            for index, blob in enumerate(slots):
                if blob is not None:
                    prepared.append(blob)
                    prepared_paths.append(os.path.join(job_dir, f"img_{index:03d}.jpg"))

        for offset, path in enumerate(local_paths or []):
            try:
                with open(path, "rb") as handle:
                    blob = handle.read()
                _prepare_and_store(job_dir, offset, blob, prepared, prepared_paths)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Skip broken file %s: %s", path, exc)
                skipped += 1
            if progress:
                progress(len(prepared) + skipped, source_count)

        if not prepared:
            # FIX-5: исходники остаются в реестре — кнопка «Повторить» сможет
            # пересобрать отчёт. Каталог задачи уберёт TTL-уборка.
            _save_failed_record(chat_id, job_id, title, opts, source, file_ids, local_paths, skipped)
            return BuildResult(
                ok=False,
                error="empty",
                skipped=skipped,
                seconds=time.monotonic() - started,
                job_id=job_id,
            )

        pdf, pages = build_document(prepared, title, opts)
        _log_job(job_id, chat_id, len(prepared), pages, time.monotonic() - started, len(pdf), source, True)
        return BuildResult(
            ok=True,
            pdf=pdf,
            pages=pages,
            photos=len(prepared),
            skipped=skipped,
            seconds=time.monotonic() - started,
            job_id=job_id,
            prepared_paths=prepared_paths,
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("Build failed for chat %s", chat_id)
        # FIX-5: не удаляем каталог задачи и сохраняем запись с исходниками,
        # иначе retry отвечает «сессия устарела», а фото уже потеряны.
        _save_failed_record(chat_id, job_id, title, opts, source, file_ids, local_paths, 0)
        _log_job(job_id, chat_id, 0, 0, time.monotonic() - started, 0, source, False)
        return BuildResult(ok=False, error=str(exc), seconds=time.monotonic() - started, job_id=job_id)
    finally:
        end_build(chat_id)


def _log_job(
    job_id: str,
    chat_id: int,
    photos: int,
    pages: int,
    seconds: float,
    pdf_bytes: int,
    source: str,
    ok: bool,
) -> None:
    """Одна строка лога на задачу: удобно считать метрики."""
    logger.info(
        "job job_id=%s chat_id=%s photos=%d pages=%d seconds=%.2f pdf_mb=%.2f source=%s ok=%s",
        job_id,
        chat_id,
        photos,
        pages,
        seconds,
        pdf_bytes / 1024 / 1024,
        source,
        ok,
    )


def result_caption(title: str, result: BuildResult) -> str:
    """Подпись к готовому документу: заголовок, фото, страницы, размер."""
    size_mb = len(result.pdf or b"") / 1024 / 1024
    caption = RESULT_CAPTION.format(
        # подпись уходит с parse_mode=HTML: «<» в заголовке не должен ломать отправку
        title=html.escape(title or RESULT_TITLE_EMPTY, quote=False),
        photos=result.photos,
        pages=result.pages,
        size=f"{size_mb:.1f}".replace(".", ","),
    )
    if result.skipped:
        caption += "\n" + RESULT_CAPTION_SKIPPED.format(count=result.skipped)
    return caption


def send_result(chat_id: int, title: str, result: BuildResult, opts: PdfOptions) -> None:
    """Отправляет готовый PDF с подписью и кнопками пересборки."""
    filename = get_safe_filename(title)
    send_document(
        chat_id,
        result.pdf or b"",
        filename,
        result_caption(title, result),
        reply_markup=result_keyboard(result.job_id, opts.color, opts.per_page),
    )


def rebuild(chat_id: int, job_id: str, opts: PdfOptions) -> BuildResult:
    """Пересобирает PDF из уже подготовленных фото (без загрузки из Telegram).

    Только сборка: отправку и обновление реестра делает вызывающий код.
    """
    started = time.monotonic()
    record = registry.get(job_id)
    if record is None or record.chat_id != chat_id:
        return BuildResult(ok=False, error="expired", seconds=time.monotonic() - started, job_id=job_id)

    images: list[bytes] = []
    for path in record.prepared_paths:
        try:
            with open(path, "rb") as handle:
                images.append(handle.read())
        except OSError:
            continue

    if not images:
        return BuildResult(ok=False, error="expired", seconds=time.monotonic() - started, job_id=job_id)

    pdf = build_pdf(images, record.title, opts)
    return BuildResult(
        ok=True,
        pdf=pdf,
        pages=max(1, (len(images) + opts.per_page - 1) // opts.per_page),
        photos=len(images),
        skipped=record.skipped,
        seconds=time.monotonic() - started,
        job_id=job_id,
        prepared_paths=record.prepared_paths,
    )


@dataclass
class JobRecord:
    """Параметры задачи — для пересборки и retry без повторной загрузки."""

    job_id: str
    chat_id: int
    title: str
    source: str
    opts: PdfOptions
    prepared_paths: list[str] = field(default_factory=list)
    skipped: int = 0
    created_at: float = field(default_factory=time.time)
    # Исходники для полного retry из реестра (FIX-5):
    # file_id Telegram — для чата, локальные пути — для Mini App.
    # Каталог задачи при ошибке не удаляется — исходники живут до TTL.
    source_file_ids: list[str] = field(default_factory=list)
    source_paths: list[str] = field(default_factory=list)


def _save_failed_record(
    chat_id: int,
    job_id: str,
    title: str,
    opts: PdfOptions,
    source: str,
    file_ids: list[str] | None,
    local_paths: list[str] | None,
    skipped: int = 0,
) -> None:
    """Сохраняет запись с исходниками упавшей задачи — кнопка «🔄 Повторить» (FIX-5).

    Без этого при ошибке источник терялся (фото чата уже очищены,
    каталог задачи удалён) и retry всегда отвечал «сессия устарела».
    """
    registry.add(
        JobRecord(
            job_id=job_id,
            chat_id=chat_id,
            title=title,
            source=source,
            opts=opts,
            skipped=skipped,
            source_file_ids=list(file_ids or []),
            source_paths=list(local_paths or []),
        )
    )


class JobRegistry:
    """Хранит параметры задач 24 ч в памяти процесса."""

    def __init__(self, ttl: int = 24 * 60 * 60) -> None:
        self._ttl = ttl
        self._jobs: dict[str, JobRecord] = {}
        self._guard = threading.Lock()

    def add(self, record: JobRecord) -> None:
        with self._guard:
            self._cleanup_locked()
            self._jobs[record.job_id] = record

    def get(self, job_id: str) -> JobRecord | None:
        with self._guard:
            record = self._jobs.get(job_id)
            if record and time.time() - record.created_at > self._ttl:
                self._jobs.pop(job_id, None)
                return None
            return record

    def _cleanup_locked(self) -> None:
        now = time.time()
        for job_id in [key for key, rec in self._jobs.items() if now - rec.created_at > self._ttl]:
            self._jobs.pop(job_id, None)

    def cleanup(self) -> int:
        with self._guard:
            before = len(self._jobs)
            self._cleanup_locked()
            return before - len(self._jobs)


registry = JobRegistry()
