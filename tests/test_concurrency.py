"""Нагрузочные свойства: пока идёт сборка, вебхуку и корню ничего не мешает."""

import io
import threading
import time

from fastapi.testclient import TestClient
from PIL import Image

from app.bot.sessions import end_build, try_begin_build
from app.main import app
from app.services.jobs import run_build, submit_job
from app.services.pdf import PdfOptions


def test_root_responds_fast_while_job_is_running():
    started = threading.Event()
    release = threading.Event()

    def slow_job():
        started.set()
        release.wait(5)

    submit_job(slow_job)
    assert started.wait(5), "job did not start"

    client = TestClient(app)
    t0 = time.perf_counter()
    response = client.get("/")
    elapsed = time.perf_counter() - t0
    release.set()

    assert response.status_code == 200
    assert elapsed < 0.2, f"/ responded in {elapsed:.3f}s while a build was running"


def test_jobs_run_sequentially():
    order = []
    lock = threading.Lock()

    def job(name):
        with lock:
            order.append(name)

    futures = [submit_job(job, f"job-{i}") for i in range(5)]
    for future in futures:
        future.result(timeout=5)

    assert order == [f"job-{i}" for i in range(5)]


def test_busy_chat_rejects_second_build(monkeypatch):
    """Пока сборка чата идёт, вторая не запускается — дублей PDF нет."""
    monkeypatch.setattr("app.services.tg_files.download_and_prepare", _fake_stream_download)

    assert try_begin_build(7) is True
    try:
        result = run_build(7, "Тест", file_ids=["a"], opts=PdfOptions())
        assert result.ok is False
        assert result.error == "busy"
    finally:
        end_build(7)


def _tiny_jpeg() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (16, 12), (200, 30, 30)).save(buffer, format="JPEG")
    return buffer.getvalue()


def _broken_prepare(src, **kwargs):
    raise ValueError("bad image")


def _fake_stream_download(file_ids, get_file_path, process, on_result, max_workers=4):
    """Заглушка потокового скачивания: все файлы «готовы» мгновенно."""
    for index in range(len(file_ids)):
        on_result(index, _tiny_jpeg())


def test_successful_build_returns_pdf(monkeypatch):
    monkeypatch.setattr("app.services.tg_files.download_and_prepare", _fake_stream_download)

    result = run_build(8, "Тест", file_ids=["a", "b"], opts=PdfOptions())

    assert result.ok is True
    assert result.pages == 2
    assert result.pdf and result.pdf.startswith(b"%PDF")
    assert len(result.prepared_paths) == 2


def test_download_failure_saves_sources_for_retry(monkeypatch):
    """FIX-5: падение скачивания → запись с исходниками → retry пересобирает."""
    from app.services.jobs import registry

    def broken_stream(file_ids, get_file_path, process, on_result, max_workers=4):
        raise RuntimeError("telegram is down")

    monkeypatch.setattr("app.services.tg_files.download_and_prepare", broken_stream)

    result = run_build(9, "Отчёт по объекту", file_ids=["f1", "f2"], opts=PdfOptions(color=True))

    assert result.ok is False
    record = registry.get(result.job_id)
    assert record is not None, "упавшая задача обязана оставить запись с исходниками (FIX-5)"
    assert record.source_file_ids == ["f1", "f2"]
    assert record.title == "Отчёт по объекту"
    assert record.opts.color is True

    # Сеть починилась: retry пересобирает из тех же исходников
    monkeypatch.setattr("app.services.tg_files.download_and_prepare", _fake_stream_download)
    retry = run_build(9, record.title, file_ids=record.source_file_ids, opts=record.opts)
    assert retry.ok is True
    assert retry.pdf and retry.pdf.startswith(b"%PDF")


def test_all_photos_broken_saves_sources_for_retry(monkeypatch):
    """FIX-5: «empty» (ни одного фото) тоже сохраняет исходники для retry."""
    from app.services.jobs import registry

    # настоящая потоковая обработка + «битые» данные: prepare_image падает на каждом
    monkeypatch.setattr("app.services.tg_files.download_file_by_id", lambda file_id, get_path: b"not-an-image")

    result = run_build(10, "Отчёт", file_ids=["x1"], opts=PdfOptions())

    assert result.ok is False
    assert result.error == "empty"
    record = registry.get(result.job_id)
    assert record is not None, "запись для retry должна быть и при «empty» (FIX-5)"
    assert record.source_file_ids == ["x1"]


def test_webapp_build_failure_keeps_source_paths(monkeypatch, tmp_path):
    """FIX-5: при ошибке каталог задачи с исходниками не удаляется."""
    from app.services.jobs import registry
    from app.storage import job_dir

    monkeypatch.setattr("app.services.jobs.prepare_image", _broken_prepare)
    src = tmp_path / "src_000.jpg"
    src.write_bytes(_tiny_jpeg())

    job_id = "webjob-1"
    result = run_build(11, "Отчёт", local_paths=[str(src)], opts=PdfOptions(), job_id=job_id, source="webapp")

    assert result.ok is False
    record = registry.get(job_id)
    assert record is not None
    assert record.source_paths == [str(src)]
    assert src.exists(), "исходники Mini App не должны удаляться при ошибке (TTL уберёт)"
    import shutil

    shutil.rmtree(job_dir(job_id), ignore_errors=True)


def test_streaming_download_keeps_only_workers_raw_blobs(monkeypatch):
    """FIX-8: в памяти одновременно не больше max_workers сырых файлов."""
    import app.services.tg_files as tg_files

    class TrackedBytes(bytes):
        stats = {"live": 0, "peak": 0}

        def __new__(cls, data):
            obj = super().__new__(cls, data)
            cls.stats["live"] += 1
            cls.stats["peak"] = max(cls.stats["peak"], cls.stats["live"])
            return obj

        def __del__(self):
            type(self).stats["live"] -= 1

    def slow_download(file_id, get_file_path):
        return TrackedBytes(b"x" * 1_000_000)

    def slow_process(blob):
        # держим сырой файл «занятым», чтобы воркеры гарантированно пересекались
        time.sleep(0.05)
        return bytes(blob[:16])

    monkeypatch.setattr(tg_files, "download_file_by_id", slow_download)

    results: list[bytes | None] = [None] * 12
    tg_files.download_and_prepare(
        [f"f{i}" for i in range(12)],
        lambda file_id: "path",
        slow_process,
        lambda index, prepared: results.__setitem__(index, prepared),
        max_workers=4,
    )

    peak = TrackedBytes.stats["peak"]
    assert peak <= 4, f"одновременно жили {peak} сырых файлов > воркеров (FIX-8)"
    assert peak >= 2, "файлы не обрабатывались параллельно — тест не доказывает потоковость"
    assert TrackedBytes.stats["live"] == 0, "все сырые байты должны быть освобождены"
    assert all(value == b"x" * 16 for value in results)


def test_streaming_download_preserves_order(monkeypatch):
    """FIX-8: результаты приходят по индексам — порядок фото сохраняется."""
    import app.services.tg_files as tg_files

    def varying_download(file_id, get_file_path):
        time.sleep((int(file_id.split("-")[1]) % 5) * 0.02)
        return f"data-{file_id}".encode()

    monkeypatch.setattr(tg_files, "download_file_by_id", varying_download)

    results: list[bytes | None] = [None] * 8
    tg_files.download_and_prepare(
        [f"f-{i}" for i in range(8)],
        lambda file_id: "path",
        lambda blob: blob.upper(),
        lambda index, prepared: results.__setitem__(index, prepared),
        max_workers=4,
    )

    assert results == [f"DATA-F-{i}".encode() for i in range(8)], "порядок исходных файлов потерян"


def test_run_build_streaming_writes_files_and_keeps_order(monkeypatch, tmp_path):
    """FIX-8: run_build пишет готовые JPEG на диск в порядке исходных file_id."""
    import app.services.tg_files as tg_files
    from app.storage import remove_job

    def color_jpeg(index: int) -> bytes:
        buffer = io.BytesIO()
        Image.new("RGB", (16, 12), ((index * 30) % 256, 20, 20)).save(buffer, format="JPEG")
        return buffer.getvalue()

    def fake_download(file_id, get_file_path):
        index = int(file_id.split("-")[1])
        time.sleep((index % 4) * 0.02)  # завершаются не по порядку
        return color_jpeg(index)

    monkeypatch.setattr(tg_files, "download_file_by_id", fake_download)
    monkeypatch.setattr("app.services.jobs.prepare_image", lambda blob, **kw: blob)

    file_ids = [f"f-{i}" for i in range(6)]
    result = run_build(12, "Порядок", file_ids=file_ids, opts=PdfOptions())

    assert result.ok is True
    assert [path.rsplit("_", 1)[-1] for path in result.prepared_paths] == [f"{i:03d}.jpg" for i in range(6)]
    with open(result.prepared_paths[0], "rb") as handle:
        assert handle.read() == color_jpeg(0), "порядок потерян: на первом месте не первое фото"
    with open(result.prepared_paths[5], "rb") as handle:
        assert handle.read() == color_jpeg(5)
    remove_job(result.job_id)
