"""Панель отчёта: текст и кнопки.

Панель — одно сообщение бота, которое всегда стоит ПОД последними фото
(логика размещения — в ``handlers._panel_flush``).
"""

import html

import telebot.types as types

from app.bot.keyboards import webapp_url
from app.bot.texts import (
    BTN_BUILD,
    BTN_CONSTRUCTOR,
    BTN_RESET,
    BTN_TITLE,
    PANEL_HEADER,
    PANEL_TITLE,
    PANEL_TITLE_EMPTY,
)


def render_panel(session) -> str:
    """Текст панели для текущего состояния сессии (HTML)."""
    if session.title:
        title = PANEL_TITLE.format(title=html.escape(session.title, quote=False))
    else:
        title = PANEL_TITLE_EMPTY
    return "\n".join([PANEL_HEADER.format(count=len(session.photos)), title])


def panel_keyboard(session) -> types.InlineKeyboardMarkup:
    """Кнопки панели: заголовок, сброс, редактор (Mini App), создать PDF."""
    markup = types.InlineKeyboardMarkup()
    markup.row(
        types.InlineKeyboardButton(BTN_TITLE, callback_data="p:title"),
        types.InlineKeyboardButton(BTN_RESET, callback_data="p:reset"),
    )
    # Мост «чат → конструктор»: ?from=chat включает импорт фото сессии (FIX-6)
    markup.row(
        types.InlineKeyboardButton(BTN_CONSTRUCTOR, web_app=types.WebAppInfo(url=webapp_url(from_chat=True))),
        types.InlineKeyboardButton(BTN_BUILD, callback_data="p:build"),
    )
    return markup
