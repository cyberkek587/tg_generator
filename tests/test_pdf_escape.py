"""Пользовательский текст в PDF не интерпретируется как разметка."""

import io

from pypdf import PdfReader

from app.services.pdf import build_pdf


def test_title_with_markup_is_literal():
    pdf = build_pdf([], 'Тест <b>&"*[_')
    text = PdfReader(io.BytesIO(pdf)).pages[0].extract_text()
    assert 'Тест <b>&"*[_' in text


def test_plain_title_is_kept():
    pdf = build_pdf([], "Такса парк")
    text = PdfReader(io.BytesIO(pdf)).pages[0].extract_text()
    assert "Такса парк" in text
