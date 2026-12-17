"""Имена файлов отчёта.

Формат: ``ДД.ММ.ГГГГ_подпись.pdf``. Дата берётся в таймзоне
``Europe/Kyiv`` (или ``TZ_NAME`` из окружения).
"""

import datetime
import re

from app.config import TZ


def get_safe_filename(caption: str) -> str:
    """Генерирует имя файла в формате дд.мм.гггг_подпись.pdf."""
    current_date = datetime.datetime.now(TZ).strftime("%d.%m.%Y")
    safe_caption = re.sub(r"[^\w\s\-\.\(\)]", "", caption, flags=re.UNICODE).strip()
    safe_caption = re.sub(r"\s+", "_", safe_caption)
    if not safe_caption:
        safe_caption = "отчет"
    return f"{current_date}_{safe_caption}.pdf"
