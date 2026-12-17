"""Бенчмарк сборки PDF.

Генерирует N синтетических фото 4032x3024 (JPEG) во временном каталоге,
прогоняет путь «подготовка → сборка» так же, как это делает приложение
(фото обрабатываются по одному), и замеряет время и пиковую память.

Запуск:
    python scripts/bench_pdf.py            # 20 и 50 фото, цвет и ч/Б
    python scripts/bench_pdf.py 30 5       # свои N
"""

import io
import os
import resource
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "123:abc")
os.environ.setdefault("USE_POLLING", "True")

from PIL import Image  # noqa: E402

from app.services.images import prepare_image  # noqa: E402
from app.services.pdf import PdfOptions, build_pdf  # noqa: E402

PHOTO_SIZE = (4032, 3024)

# FIX-8: сценарий «60 документов по 8 МБ» с замоканным загрузчиком
STREAM_COUNT = 60
STREAM_RAW_MB = 8
STREAM_BUDGET_MB = 300.0


def make_photo(index: int) -> bytes:
    """Синтетическое «фото»: градиент, похожий по размеру на реальный снимок."""
    base = Image.new("RGB", (504, 378))
    pixels = base.load()
    for y in range(378):
        for x in range(504):
            pixels[x, y] = ((x * 3 + index * 7) % 256, (y * 5 + index * 11) % 256, ((x + y) // 2) % 256)
    image = base.resize(PHOTO_SIZE, Image.Resampling.BILINEAR)
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=88)
    return buffer.getvalue()


def prepare_photos(directory: str, count: int) -> list[str]:
    """Пишет синтетические фото на диск — как они лежали бы в задаче."""
    paths = []
    for index in range(count):
        path = os.path.join(directory, f"photo_{index:03d}.jpg")
        with open(path, "wb") as handle:
            handle.write(make_photo(index))
        paths.append(path)
    return paths


def generate_in_subprocess(directory: str, count: int) -> None:
    """Генерирует фото в отдельном процессе, чтобы не завышать пик памяти бенча."""
    subprocess.run(
        [sys.executable, os.path.abspath(__file__), "--generate", directory, str(count)],
        check=True,
    )

def peak_rss_mb() -> float:
    """Пиковое потребление RSS процесса в МБ."""
    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return usage / 1024


def run_case(count: int, color: bool, paths: list[str]) -> tuple[float, float, int]:
    started = time.perf_counter()
    prepared: list[bytes] = []
    for path in paths[:count]:
        with open(path, "rb") as handle:
            prepared.append(prepare_image(handle.read()))
    pdf = build_pdf(prepared, f"Бенчмарк {count} фото", PdfOptions(color=color))
    return time.perf_counter() - started, peak_rss_mb(), len(pdf)


def make_padded_jpeg(size_mb: int = STREAM_RAW_MB) -> bytes:
    """Реальный JPEG, распухший нулевым хвостом до size_mb — «фото-документ»."""
    base = Image.new("RGB", (800, 600))
    pixels = base.load()
    for y in range(0, 600, 40):
        for x in range(800):
            pixels[x, y] = ((x * 3) % 256, (y * 5) % 256, 0)
    buffer = io.BytesIO()
    base.save(buffer, format="JPEG", quality=88)
    jpeg = buffer.getvalue()
    return jpeg + b"\x00" * (size_mb * 1024 * 1024 - len(jpeg))


def stream_scenario(count: int = STREAM_COUNT, raw_mb: int = STREAM_RAW_MB) -> int:
    """FIX-8: «{count} документов по {raw_mb} МБ» с замоканным загрузчиком.

    Раньше download_many копил все сырые файлы разом (8 МБ × 60 = 480 МБ
    чистыми байтами — OOM на 512 МБ). Теперь download_and_prepare держит
    в памяти не больше 4 исходников одновременно. Пик печатаем в отчёт и
    сверяем с бюджетом 300 МБ.
    """
    from app.services import tg_files
    from app.services.tg_files import download_and_prepare

    template = make_padded_jpeg(raw_mb)
    workdir = tempfile.mkdtemp(prefix="bench_stream_")

    def fake_download(file_id, get_file_path):
        # каждая «загрузка» — свежая копия raw_mb МБ, как по сети
        return bytes(memoryview(template))

    # замоканный загрузчик: сеть не трогаем, память меряем честно
    tg_files.download_file_by_id = fake_download

    stats = {"done": 0}
    try:
        def on_result(index: int, prepared: bytes | None) -> None:
            path = os.path.join(workdir, f"img_{index:03d}.jpg")
            with open(path, "wb") as handle:
                handle.write(prepared or b"")
            stats["done"] += 1

        started = time.perf_counter()
        download_and_prepare(
            [f"doc_{i}" for i in range(count)],
            lambda file_id: file_id,
            lambda blob: prepare_image(blob, max_side=1600, quality=80),
            on_result,
            max_workers=4,
        )
        elapsed = time.perf_counter() - started
        peak = peak_rss_mb()
        within = peak < STREAM_BUDGET_MB
        print(
            f"stream: {count} docs x {raw_mb} MB | {elapsed:6.2f}s | "
            f"peak RSS {peak:7.1f} MB | budget < {STREAM_BUDGET_MB:.0f} MB -> "
            f"{'OK' if within else 'OVER BUDGET'} | prepared {stats['done']}/{count}"
        )
        return 0 if within else 1
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def main() -> int:
    counts = [int(value) for value in sys.argv[1:]] or [20, 50]
    workdir = tempfile.mkdtemp(prefix="bench_pdf_")
    try:
        generate_in_subprocess(workdir, max(counts))
        paths = [os.path.join(workdir, name) for name in sorted(os.listdir(workdir))]
        total_mb = sum(os.path.getsize(path) for path in paths) / 1024 / 1024
        print(f"synthetic photos: {max(counts)} x {PHOTO_SIZE[0]}x{PHOTO_SIZE[1]} JPEG, {total_mb:.1f} MB")

        for count in counts:
            for color in (True, False):
                elapsed, peak, pdf_bytes = run_case(count, color, paths)
                mode = "color" if color else "b/w"
                print(
                    f"{count:>3} photos | {mode:<5} | {elapsed:6.2f}s | "
                    f"peak RSS {peak:7.1f} MB | pdf {pdf_bytes / 1024 / 1024:5.2f} MB"
                )

        # FIX-8: потоковый сценарий — в отдельном процессе, чтобы пик памяти
        # не смешивался с обычными прогонами выше
        result = subprocess.run(
            [sys.executable, os.path.abspath(__file__), "--stream"],
            check=False,
            capture_output=True,
            text=True,
        )
        if result.stdout.strip():
            print(result.stdout.strip())
        if result.stderr.strip():
            print(result.stderr.strip(), file=sys.stderr)
        if result.returncode != 0:
            print(f"stream scenario FAILED (exit {result.returncode}): пик превысил бюджет")
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 3 and sys.argv[1] == "--generate":
        prepare_photos(sys.argv[2], int(sys.argv[3]))
        raise SystemExit(0)
    if len(sys.argv) > 1 and sys.argv[1] == "--stream":
        raise SystemExit(stream_scenario())
    raise SystemExit(main())
