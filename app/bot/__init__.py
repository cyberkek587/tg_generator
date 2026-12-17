"""Экземпляр TeleBot.

Один инстанс на всё приложение: хендлеры регистрируются в
:mod:`app.bot.handlers`, API-модули используют его для отправки сообщений.
"""

import telebot

from app.config import BOT_TOKEN

bot = telebot.TeleBot(BOT_TOKEN, threaded=False)
