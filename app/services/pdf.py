"""Сборка PDF на reportlab.

Потоковая обработка: на каждой странице живёт только одно декодированное
изображение. JPEG встраивается как есть (через ``ImageReader``), без
перекодирования; для ч/б изображение заранее переводится в градации серого.
"""

import datetime
import gc
import io
import logging
import math
import os
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from app.config import DEFAULT_PAGE_NUMBERS, TZ
from app.services.images import to_grayscale_jpeg

logger = logging.getLogger("tg_generator.pdf")

PAGE_W, PAGE_H = A4
MARGIN = 20 * mm
GAP = 6 * mm
FOOTER_SPACE = 10 * mm

FONT_REGULAR = "DejaVuSans"
FONT_BOLD = "DejaVuSans-Bold"
TITLE_SIZE = 16
TITLE_LEADING = 20
PAGE_NUMBER_SIZE = 9

BORDER_COLOR = HexColor("#EEEEEE")
FOOTER_COLOR = HexColor("#888888")

_FONT_DIRS = (
    "/usr/share/fonts/truetype/dejavu",
    "/usr/share/fonts/dejavu",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts"),
)


def _font_path(filename: str) -> str | None:
    for directory in _FONT_DIRS:
        candidate = os.path.join(directory, filename)
        if os.path.exists(candidate):
            return candidate
    return None


def _register_fonts() -> bool:
    """Регистрирует DejaVu Sans. Возвращает False, если шрифтов нет."""
    regular = _font_path("DejaVuSans.ttf")
    bold = _font_path("DejaVuSans-Bold.ttf")
    if not regular or not bold:
        logger.error("DejaVu fonts not found: PDF will use Helvetica fallback")
        return False
    pdfmetrics.registerFont(TTFont(FONT_REGULAR, regular))
    pdfmetrics.registerFont(TTFont(FONT_BOLD, bold))
    return True


_FONTS_OK = _register_fonts()
_TEXT_FONT = FONT_REGULAR if _FONTS_OK else "Helvetica"
_TITLE_FONT = FONT_BOLD if _FONTS_OK else "Helvetica-Bold"


@dataclass
class PdfOptions:
    """Параметры документа."""

    color: bool = False
    per_page: int = 1
    page_numbers: bool = DEFAULT_PAGE_NUMBERS
    date_in_footer: bool = False

    def __post_init__(self) -> None:
        if self.per_page not in (1, 2, 4):
            self.per_page = 1


def count_pages(photo_count: int, per_page: int) -> int:
    """Число страниц: минимум одна, даже если фото не осталось."""
    per_page = per_page if per_page in (1, 2, 4) else 1
    return max(1, math.ceil(photo_count / per_page))


def _split_long_word(word: str, font: str, size: int, max_width: float) -> list[str]:
    """Режет одно слишком длинное слово по символам."""
    chunks: list[str] = []
    current = ""
    for char in word:
        candidate = current + char
        if pdfmetrics.stringWidth(candidate, font, size) <= max_width or not current:
            current = candidate
        else:
            chunks.append(current)
            current = char
    if current:
        chunks.append(current)
    return chunks


def wrap_text(text: str, font: str, size: int, max_width: float) -> list[str]:
    """Переносит текст по словам, а длинные слова — по символам."""
    words = " ".join(text.split()).split(" ")
    lines: list[str] = []
    current = ""
    for word in words:
        if pdfmetrics.stringWidth(word, font, size) > max_width:
            for piece in _split_long_word(word, font, size, max_width):
                candidate = f"{current} {piece}".strip()
                if pdfmetrics.stringWidth(candidate, font, size) <= max_width:
                    current = candidate
                else:
                    if current:
                        lines.append(current)
                    current = piece
            continue
        candidate = f"{current} {word}".strip()
        if pdfmetrics.stringWidth(candidate, font, size) <= max_width:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines or [""]


def _cells(area_x: float, area_y: float, area_w: float, area_h: float, per_page: int) -> list[tuple[float, float, float, float]]:
    """Возвращает прямоугольники ячеек для одной страницы."""
    if per_page == 1:
        return [(area_x, area_y, area_w, area_h)]
    if per_page == 2:
        cell_h = (area_h - GAP) / 2
        return [
            (area_x, area_y + cell_h + GAP, area_w, cell_h),
            (area_x, area_y, area_w, cell_h),
        ]  # fmt: skip
    cell_w = (area_w - GAP) / 2
    cell_h = (area_h - GAP) / 2
    return [
        (area_x, area_y + cell_h + GAP, cell_w, cell_h),
        (area_x + cell_w + GAP, area_y + cell_h + GAP, cell_w, cell_h),
        (area_x, area_y, cell_w, cell_h),
        (area_x + cell_w + GAP, area_y, cell_w, cell_h),
    ]


def _draw_image(c: canvas.Canvas, jpeg: bytes, cell: tuple[float, float, float, float]) -> None:
    """Вписывает JPEG в ячейку, сохраняя пропорции, и рисует рамку."""
    x, y, w, h = cell
    reader = ImageReader(io.BytesIO(jpeg))
    img_w, img_h = reader.getSize()
    if not img_w or not img_h:
        return
    scale = min(w / img_w, h / img_h)
    draw_w = img_w * scale
    draw_h = img_h * scale
    draw_x = x + (w - draw_w) / 2
    draw_y = y + (h - draw_h) / 2

    c.setStrokeColor(BORDER_COLOR)
    c.setLineWidth(0.5)
    c.rect(draw_x, draw_y, draw_w, draw_h, stroke=1, fill=0)
    c.drawImage(reader, draw_x, draw_y, draw_w, draw_h, preserveAspectRatio=False, mask="auto")


def _draw_page(
    c: canvas.Canvas,
    photos: Sequence[bytes],
    title: str | None,
    page_number: int,
    total_pages: int,
    opts: PdfOptions,
    date_text: str,
) -> None:
    """Рисает одну страницу: заголовок (на первой), сетку фото, колонтитул."""
    area_x = MARGIN
    area_w = PAGE_W - 2 * MARGIN
    top = PAGE_H - MARGIN

    if title:
        lines = wrap_text(title, _TITLE_FONT, TITLE_SIZE, area_w)
        y = top - TITLE_SIZE
        for line in lines:
            c.setFont(_TITLE_FONT, TITLE_SIZE)
            c.drawCentredString(PAGE_W / 2, y, line)
            y -= TITLE_LEADING
        top = y - 4 * mm

    bottom = MARGIN
    if opts.page_numbers or opts.date_in_footer:
        bottom += FOOTER_SPACE

    area_h = top - bottom
    cells = _cells(area_x, bottom, area_w, area_h, opts.per_page)

    for jpeg, cell in zip(photos, cells, strict=False):
        _draw_image(c, jpeg, cell)

    if opts.page_numbers:
        c.setFont(_TEXT_FONT, PAGE_NUMBER_SIZE)
        c.setFillColor(FOOTER_COLOR)
        c.drawCentredString(PAGE_W / 2, MARGIN / 2 + 2, f"{page_number} / {total_pages}")
        c.setFillColor(HexColor("#000000"))

    if opts.date_in_footer and date_text:
        c.setFont(_TEXT_FONT, PAGE_NUMBER_SIZE)
        c.setFillColor(FOOTER_COLOR)
        c.drawRightString(PAGE_W - MARGIN, MARGIN / 2 + 2, date_text)
        c.setFillColor(HexColor("#000000"))


def build_pdf(images: Iterable[bytes], title: str, opts: PdfOptions | None = None) -> bytes:
    """Собирает PDF из подготовленных JPEG.

    ``images`` — сжатые JPEG в цвете; ч/б применяется здесь, чтобы можно было
    пересобрать тот же отчёт в цвете без повторной загрузки фото.
    """
    opts = opts or PdfOptions()
    photos = list(images)
    total_pages = count_pages(len(photos), opts.per_page)

    date_text = datetime.datetime.now(TZ).strftime("%d.%m.%Y")

    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=A4)
    c.setTitle(title[:200])
    c.setAuthor("tg_generator")

    for page_index in range(total_pages):
        chunk = photos[page_index * opts.per_page : (page_index + 1) * opts.per_page]
        processed = [photo if opts.color else to_grayscale_jpeg(photo) for photo in chunk]
        _draw_page(
            c,
            processed,
            title if page_index == 0 and title else None,
            page_index + 1,
            total_pages,
            opts,
            date_text,
        )
        c.showPage()
        # reportlab держит декодированные данные изображений до save():
        # принудительно освобождаем их, чтобы память не росла с числом страниц.
        del processed
        gc.collect()

    c.save()
    return buffer.getvalue()


def send_document(
    chat_id: int,
    pdf_bytes: bytes,
    filename: str,
    caption: str,
    reply_markup=None,
) -> bool:
    """Отправляет готовый PDF в чат через бота."""
    from app.bot import bot  # локальный импорт: без цикла на старте

    bot.send_document(
        chat_id,
        document=io.BytesIO(pdf_bytes),
        caption=caption,
        visible_file_name=filename,
        parse_mode="HTML",
        reply_markup=reply_markup,
    )
    return True


def build_document(images: list[bytes], title: str, opts: PdfOptions) -> tuple[bytes, int]:
    """Собирает PDF из подготовленных JPEG (без отправки)."""
    pdf_bytes = build_pdf(images, title, opts)
    return pdf_bytes, count_pages(len(images), opts.per_page)
