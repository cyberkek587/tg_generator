"""Утилиты тестов: генерация тестовых изображений."""

import io

from PIL import Image


def make_jpeg(size=(120, 80), color=(200, 30, 30), quality=85) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format="JPEG", quality=quality)
    return buffer.getvalue()


def make_jpeg_with_exif(size=(400, 200), orientation=6) -> bytes:
    image = Image.new("RGB", size, (10, 120, 220))
    exif = Image.Exif()
    exif[0x0112] = orientation
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", exif=exif)
    return buffer.getvalue()


def make_png_rgba(size=(100, 100)) -> bytes:
    image = Image.new("RGBA", size, (0, 0, 0, 0))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def jpeg_size(data: bytes) -> tuple[int, int]:
    with Image.open(io.BytesIO(data)) as img:
        img.load()
        return img.size
