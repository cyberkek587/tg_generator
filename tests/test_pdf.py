"""Раскладка PDF: страницы, ч/Б, длинный заголовок, битые фото."""

import io
from unittest.mock import Mock

from pypdf import PdfReader

from app.services.jobs import run_build
from app.services.pdf import PdfOptions, build_pdf, count_pages, wrap_text
from tests.utils import make_jpeg, make_jpeg_with_exif


def _pages(pdf: bytes) -> int:
    return len(PdfReader(io.BytesIO(pdf)).pages)


def test_one_photo_per_page_by_default():
    pdf = build_pdf([make_jpeg() for _ in range(3)], "Отчёт")
    assert _pages(pdf) == 3


def test_two_photos_per_page():
    pdf = build_pdf([make_jpeg() for _ in range(5)], "Отчёт", PdfOptions(per_page=2))
    assert _pages(pdf) == 3


def test_four_photos_per_page():
    pdf = build_pdf([make_jpeg() for _ in range(7)], "Отчёт", PdfOptions(per_page=4))
    assert _pages(pdf) == 2


def test_empty_document_has_one_page():
    pdf = build_pdf([], "Пусто")
    assert _pages(pdf) == 1


def test_count_pages_matches_layout():
    assert count_pages(0, 1) == 1
    assert count_pages(1, 1) == 1
    assert count_pages(5, 2) == 3
    assert count_pages(8, 4) == 2
    assert count_pages(9, 4) == 3


def test_color_and_grayscale_differ():
    photos = [make_jpeg(color=(200, 20, 20))]
    color_pdf = build_pdf(photos, "Отчёт", PdfOptions(color=True))
    gray_pdf = build_pdf(photos, "Отчёт", PdfOptions(color=False))
    assert color_pdf != gray_pdf


def test_long_title_is_wrapped():
    title = "Очень длинный заголовок отчёта " * 12
    pdf = build_pdf([make_jpeg()], title)
    assert _pages(pdf) == 1
    assert len(wrap_text(title, "DejaVuSans-Bold", 16, 500)) > 1


def test_preview_title_is_rendered_on_first_pdf_page_only():
    photos = [make_jpeg(), make_jpeg()]
    edited_title = "Обновлённый заголовок из предпросмотра"
    pages = PdfReader(io.BytesIO(build_pdf(photos, edited_title))).pages

    assert edited_title in pages[0].extract_text()
    assert edited_title not in pages[1].extract_text()


def test_vertical_photo_with_exif_keeps_orientation():
    from app.services.images import prepare_image

    prepared = prepare_image(make_jpeg_with_exif(size=(400, 200), orientation=6))
    pdf = build_pdf([prepared], "Отчёт")
    assert _pages(pdf) == 1


def test_broken_photo_is_skipped_not_fatal(monkeypatch):
    monkeypatch.setattr("app.services.jobs.prepare_image", lambda src, **kw: (_ for _ in ()).throw(ValueError("bad")))
    monkeypatch.setattr("app.services.tg_files.download_file_by_id", lambda file_id, get_path: b"x")

    result = run_build(11, "Отчёт", file_ids=["a"], opts=PdfOptions())
    assert result.ok is False
    assert result.error == "empty"


def test_skipped_photos_do_not_break_report(monkeypatch):
    good = make_jpeg()

    def fake_prepare(src, **kwargs):
        if src == b"broken":
            raise ValueError("bad image")
        return good

    def fake_download(file_id, get_file_path):
        return b"broken" if file_id == "a" else b"ok"

    monkeypatch.setattr("app.services.jobs.prepare_image", fake_prepare)
    monkeypatch.setattr("app.services.tg_files.download_file_by_id", fake_download)

    result = run_build(12, "Отчёт", file_ids=["a", "b"], opts=PdfOptions())
    assert result.ok is True
    assert result.skipped == 1
    assert result.pages == 1


def test_page_numbers_work_without_date_footer():
    photos = [make_jpeg() for _ in range(3)]
    pdf = build_pdf(photos, "Отчёт", PdfOptions(page_numbers=True))
    text = PdfReader(io.BytesIO(pdf)).pages[0].extract_text()
    assert "1 / 3" in text


def test_date_footer_is_optional_and_off_by_default():
    from datetime import datetime

    from app.config import TZ

    photo = make_jpeg()
    default_text = PdfReader(io.BytesIO(build_pdf([photo], "Отчёт"))).pages[0].extract_text()
    date_text = datetime.now(TZ).strftime("%d.%m.%Y")
    assert date_text not in default_text
    enabled_text = PdfReader(
        io.BytesIO(build_pdf([photo], "Отчёт", PdfOptions(date_in_footer=True)))
    ).pages[0].extract_text()
    assert date_text in enabled_text


def test_photo_area_keeps_two_centimetre_margins_and_title(monkeypatch):
    from app.services import pdf

    for per_page in (1, 2, 4):
        cells = []
        monkeypatch.setattr(pdf, "_draw_image", lambda canvas, jpeg, cell, captured=cells: captured.append(cell))
        pdf._draw_page(
            Mock(), [b"photo"] * per_page, "Заголовок первой страницы", 1, 1,
            PdfOptions(per_page=per_page, page_numbers=True), date_text="",
        )

        assert len(cells) == per_page
        for x, y, width, height in cells:
            assert x >= pdf.MARGIN
            assert y >= pdf.MARGIN
            assert x + width <= pdf.PAGE_W - pdf.MARGIN
            assert y + height < pdf.PAGE_H - pdf.MARGIN


def test_two_photo_cells_are_equal_and_stacked_top_to_bottom():
    from app.services import pdf

    cells = pdf._cells(20, 30, 400, 600, 2)

    assert len(cells) == 2
    top, bottom = cells
    assert top[0] == bottom[0]
    assert top[2] == bottom[2]
    assert top[3] == bottom[3]
    assert top[1] > bottom[1]
    assert top[1] == bottom[1] + bottom[3] + pdf.GAP


def test_image_is_scaled_to_fit_cell_without_distortion(monkeypatch):
    from app.services import pdf

    for image_size, expected in (
        ((1600, 900), (100, 56.25)),
        ((900, 1600), (56.25, 100)),
        ((1200, 1200), (100, 100)),
        ((2400, 600), (100, 25)),
    ):
        canvas = Mock()
        monkeypatch.setattr(pdf, "ImageReader", lambda _source, size=image_size: Mock(getSize=lambda: size))
        pdf._draw_image(canvas, b"jpeg", (0, 0, 100, 100))

        draw_args = canvas.drawImage.call_args.args
        assert draw_args[3] == expected[0]
        assert draw_args[4] == expected[1]
        assert draw_args[1] == (100 - expected[0]) / 2
        assert draw_args[2] == (100 - expected[1]) / 2


def test_pdf_builder_uses_expected_a4_cells_for_one_and_two_photos(monkeypatch):
    from app.services import pdf

    for per_page in (1, 2):
        captured = []
        monkeypatch.setattr(
            pdf,
            "_draw_image",
            lambda _canvas, _jpeg, cell, target=captured: target.append(cell),
        )
        photos = [make_jpeg(size=(1600, 900)), make_jpeg(size=(900, 1600))][:per_page]
        document = build_pdf(photos, "Проверка геометрии", PdfOptions(per_page=per_page))
        page = PdfReader(io.BytesIO(document)).pages[0]

        assert abs(float(page.mediabox.width) - pdf.PAGE_W) < 0.001
        assert abs(float(page.mediabox.height) - pdf.PAGE_H) < 0.001
        assert len(captured) == per_page
        for x, y, width, height in captured:
            assert x == pdf.MARGIN
            assert width == pdf.PAGE_W - 2 * pdf.MARGIN
            assert y >= pdf.MARGIN
            assert y + height <= pdf.PAGE_H - pdf.MARGIN
        if per_page == 2:
            assert captured[0][1] > captured[1][1]
            assert captured[0][3] == captured[1][3]
            assert captured[0][1] == captured[1][1] + captured[1][3] + pdf.GAP


def test_generated_pdf_image_matrices_match_fitted_image_bounds_on_multiple_pages():
    from app.services import pdf

    sizes = [(1600, 900), (900, 1600), (1200, 1200), (2400, 600), (600, 2400)]
    photos = [make_jpeg(size=size) for size in sizes]

    for per_page in (1, 2, 4):
        reader = PdfReader(io.BytesIO(build_pdf(photos, "Геометрия", PdfOptions(per_page=per_page))))
        assert len(reader.pages) == count_pages(len(photos), per_page)

        for page_index, page in enumerate(reader.pages):
            expected_count = min(per_page, len(photos) - page_index * per_page)
            operations = page.get_contents().operations
            image_bounds = [args for args, operator in operations if operator == b"re"]
            image_matrices = [
                args for args, operator in operations
                if operator == b"cm" and tuple(float(value) for value in args) != (1, 0, 0, 1, 0, 0)
            ]

            assert len(image_bounds) == expected_count
            assert len(image_matrices) == expected_count
            for image_index, (bounds, matrix) in enumerate(zip(image_bounds, image_matrices, strict=True)):
                x, y, width, height = (float(value) for value in bounds)
                matrix_width, zero_x, zero_y, matrix_height, matrix_x, matrix_y = (
                    float(value) for value in matrix
                )
                assert abs(matrix_width - width) < 0.001
                assert abs(matrix_height - height) < 0.001
                assert abs(matrix_x - x) < 0.001
                assert abs(matrix_y - y) < 0.001
                assert zero_x == zero_y == 0
                assert x + 0.001 >= pdf.MARGIN
                assert y + 0.001 >= pdf.MARGIN
                assert x + width <= pdf.PAGE_W - pdf.MARGIN + 0.001
                assert y + height <= pdf.PAGE_H - pdf.MARGIN + 0.001
                source_width, source_height = sizes[page_index * per_page + image_index]
                assert abs((width / height) - (source_width / source_height)) < 0.001


def test_no_page_numbers_when_disabled():
    pdf = build_pdf([make_jpeg()], "Отчёт", PdfOptions(page_numbers=False))
    text = PdfReader(io.BytesIO(pdf)).pages[0].extract_text()
    assert "1 /" not in text
