"""Подготовка изображений: открыть → EXIF → ресайз → JPEG bytes.

Фото всегда хранится в цвете: ч/б применяется только при сборке PDF,
чтобы кнопку «пересобрать в цвете» можно было сделать без повторной загрузки.
"""

import io
import logging
import os

from PIL import Image, ImageOps

from app.config import IMAGE_JPEG_QUALITY, IMAGE_MAX_SIDE

logger = logging.getLogger("tg_generator.images")

try:  # pragma: no cover - зависит от установленного пакета
    from pillow_heif import register_heif_opener

    register_heif_opener()
    HEIF_SUPPORTED = True
except Exception:  # pragma: no cover - pragma no cover:_optional dependency
    HEIF_SUPPORTED = False
    logger.info("pillow-heif is not available, HEIC will not be decoded")

_TRANSPARENT_MODES = {"RGBA", "LA", "PA"}


def _flatten_to_rgb(image: Image.Image) -> Image.Image:
    """Приводит изображение к RGB, кладя прозрачность на белый фон."""
    if image.mode == "RGB":
        return image
    if image.mode in _TRANSPARENT_MODES or (image.mode == "P" and "transparency" in image.info):
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.getchannel("A"))
        rgba.close()
        return background
    return image.convert("RGB")


def prepare_image(
    src: bytes | bytearray | str | os.PathLike[str],
    max_side: int = IMAGE_MAX_SIDE,
    quality: int = IMAGE_JPEG_QUALITY,
) -> bytes:
    """Возвращает JPEG (RGB) не длиннее ``max_side`` по большей стороне.

    Для JPEG вызывается ``draft``: декодирование сразу идёт в уменьшенном
    масштабе, что сильно экономит память на больших снимках.
    """
    if isinstance(src, (bytes, bytearray)):
        source = io.BytesIO(bytes(src))
        img = Image.open(source)
    else:
        img = Image.open(src)

    try:
        if img.format == "JPEG":
            img.draft("RGB", (max_side, max_side))

        oriented = ImageOps.exif_transpose(img)
        try:
            oriented.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            rgb = _flatten_to_rgb(oriented)
            try:
                buffer = io.BytesIO()
                rgb.save(buffer, format="JPEG", quality=quality)
                return buffer.getvalue()
            finally:
                if rgb is not oriented:
                    rgb.close()
        finally:
            if oriented is not img:
                oriented.close()
    finally:
        img.close()


def prepare_image_or_none(src: bytes | str, max_side: int = IMAGE_MAX_SIDE, quality: int = IMAGE_JPEG_QUALITY) -> bytes | None:
    """Как :func:`prepare_image`, но битый файл возвращает ``None``."""
    try:
        return prepare_image(src, max_side=max_side, quality=quality)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Broken image skipped: %s", exc)
        return None


def to_grayscale_jpeg(jpeg: bytes, quality: int = IMAGE_JPEG_QUALITY) -> bytes:
    """Переводит готовый JPEG в оттенки серого (для ч/б-режима PDF)."""
    with Image.open(io.BytesIO(jpeg)) as img:
        gray = img.convert("L")
        buffer = io.BytesIO()
        gray.save(buffer, format="JPEG", quality=quality)
        return buffer.getvalue()
