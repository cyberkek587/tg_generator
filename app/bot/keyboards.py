"""Сборка inline-клавиатур.

Каждая функция возвращает готовый ``InlineKeyboardMarkup``. Хендлеры не
собирают разметку вручную — так проще менять состав кнопок.
"""

import telebot.types as types

from app.bot.texts import (
    BTN_CONSTRUCTOR,
    BTN_NEW_REPORT,
    BTN_REBUILD_BW,
    BTN_REBUILD_COLOR,
    BTN_REBUILD_LAYOUT,
    BTN_RETRY,
)
from app.config import APP_URL


def webapp_url(from_chat: bool = False) -> str:
    """URL Mini App. ``?from=chat`` включает мост «чат → конструктор» (FIX-6)."""
    url = APP_URL or "https://your-render-url.onrender.com/app"
    return f"{url}?from=chat" if from_chat else url


def _webapp_button(text: str, from_chat: bool = False) -> types.InlineKeyboardButton:
    return types.InlineKeyboardButton(text, web_app=types.WebAppInfo(url=webapp_url(from_chat)))


def webapp_keyboard() -> types.InlineKeyboardMarkup:
    """Кнопка «Открыть Конструктор» (Mini App)."""
    markup = types.InlineKeyboardMarkup()
    markup.add(_webapp_button(BTN_CONSTRUCTOR))
    return markup


def next_layout(per_page: int) -> int:
    """Следующая раскладка по кругу: 1 → 2 → 4 → 1."""
    return {1: 2, 2: 4, 4: 1}.get(per_page, 2)


def result_keyboard(job_id: str, color: bool, per_page: int) -> types.InlineKeyboardMarkup:
    """Кнопки под готовым PDF.

    v3.3: кнопка показывает и кодирует ЦЕЛЕВОЕ состояние (``r:<job>:c:<0|1>``,
    ``r:<job>:l:<1|2|4>``) — под PDF «2 на стр.» будет «▦ 4 на стр.», и кнопка
    любого из старых документов делает ровно то, что на ней написано.
    """
    target = next_layout(per_page)
    markup = types.InlineKeyboardMarkup()
    markup.row(
        types.InlineKeyboardButton(
            BTN_REBUILD_BW if color else BTN_REBUILD_COLOR,
            callback_data=f"r:{job_id}:c:{0 if color else 1}",
        ),
        types.InlineKeyboardButton(BTN_REBUILD_LAYOUT.format(count=target), callback_data=f"r:{job_id}:l:{target}"),
    )
    markup.row(types.InlineKeyboardButton(BTN_NEW_REPORT, callback_data="p:new"))
    return markup


def retry_keyboard(job_id: str) -> types.InlineKeyboardMarkup:
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton(BTN_RETRY, callback_data=f"retry:{job_id}"))
    return markup


def constructor_keyboard(session=None) -> types.InlineKeyboardMarkup:
    """Кнопка «Конструктор». С фото в сессии — с "?from=chat" (FIX-6)."""
    from_chat = bool(session is not None and getattr(session, "photos", None))
    markup = types.InlineKeyboardMarkup()
    markup.add(_webapp_button(BTN_CONSTRUCTOR, from_chat))
    return markup


def pdf_editor_keyboard(token: str, chat_id: int) -> types.InlineKeyboardMarkup:
    """Открывает Mini App для редактирования загруженного PDF."""
    url = f"{webapp_url()}?pdf_edit={token}&chat_id={chat_id}"
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton("✏️ Редактор", web_app=types.WebAppInfo(url=url)))
    return markup
