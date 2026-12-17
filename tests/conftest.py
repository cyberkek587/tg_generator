import os

# Окружение для импорта приложения в тестах: без реального Telegram.
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "123:abc")
os.environ.setdefault("USE_POLLING", "True")
os.environ.pop("RENDER_EXTERNAL_URL", None)
