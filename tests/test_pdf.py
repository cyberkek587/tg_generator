"""Раскладка PDF: страницы, ч/Б, длинный заголовок, битые фото."""

import io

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


def test_page_numbers_and_date_footer():
    photos = [make_jpeg() for _ in range(3)]
    pdf = build_pdf(photos, "Отчёт", PdfOptions(page_numbers=True, date_in_footer=True))
    text = PdfReader(io.BytesIO(pdf)).pages[0].extract_text()
    assert "1 / 3" in text
    assert "20" in text  # год в дате


def test_no_page_numbers_when_disabled():
    pdf = build_pdf([make_jpeg()], "Отчёт", PdfOptions(page_numbers=False))
    text = PdfReader(io.BytesIO(pdf)).pages[0].extract_text()
    assert "1 /" not in text
