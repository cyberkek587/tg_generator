"""Подготовка изображений: ресайз, EXIF, прозрачность, битые файлы."""

import io

from PIL import Image

from app.services.images import prepare_image, prepare_image_or_none, to_grayscale_jpeg
from tests.utils import jpeg_size, make_jpeg, make_jpeg_with_exif, make_png_rgba


def test_prepare_image_limits_side():
    data = prepare_image(make_jpeg(size=(2400, 1600)), max_side=1600)
    width, height = jpeg_size(data)
    assert max(width, height) == 1600


def test_prepare_image_keeps_small_image():
    data = prepare_image(make_jpeg(size=(300, 200)), max_side=1600)
    assert jpeg_size(data) == (300, 200)


def test_prepare_image_applies_exif_orientation():
    data = prepare_image(make_jpeg_with_exif(size=(400, 200), orientation=6))
    width, height = jpeg_size(data)
    assert height > width, "EXIF-поворот должен дать вертикальное фото"


def test_prepare_image_flattens_transparency_to_white():
    data = prepare_image(make_png_rgba())
    with Image.open(io.BytesIO(data)) as img:
        assert img.mode == "RGB"
        assert img.getpixel((0, 0))[0] > 240


def test_prepare_image_keeps_color():
    """Цвет не применяется на этапе подготовки — ч/Б делается при сборке."""
    data = prepare_image(make_jpeg(color=(220, 20, 20)))
    with Image.open(io.BytesIO(data)) as img:
        red, green, blue = img.getpixel((10, 10))
    assert red > 150 and green < 100


def test_prepare_image_output_is_jpeg():
    data = prepare_image(make_png_rgba())
    assert data[:3] == b"\xff\xd8\xff"


def test_prepare_image_skips_broken_file():
    assert prepare_image_or_none(b"definitely not an image") is None


def test_prepare_image_accepts_path(tmp_path):
    path = tmp_path / "photo.jpg"
    path.write_bytes(make_jpeg(size=(500, 500)))
    data = prepare_image(str(path), max_side=200)
    assert max(jpeg_size(data)) == 200


def test_grayscale_jpeg_is_gray():
    gray = to_grayscale_jpeg(make_jpeg(color=(200, 40, 40)))
    with Image.open(io.BytesIO(gray)) as img:
        red, green, blue = img.convert("RGB").getpixel((10, 10))
    assert abs(red - green) < 5 and abs(green - blue) < 5
