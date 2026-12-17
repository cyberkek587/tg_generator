"""Мост «чат → конструктор» (FIX-6): ?from=chat в кнопках и уборка панели."""

from unittest import mock

import telebot.types as types

from app.bot.keyboards import constructor_keyboard, webapp_url
from app.bot.panel import panel_keyboard
from app.bot.sessions import get_session, reset_session


def _webapp_urls(markup: types.InlineKeyboardMarkup) -> list[str]:
    urls = []
    for row in markup.keyboard:
        for button in row:
            if getattr(button, "web_app", None):
                urls.append(button.web_app.url)
    return urls


def test_panel_constructor_button_has_from_chat(monkeypatch):
    """Кнопка «Конструктор» в панели открывает Mini App с ?from=chat (FIX-6)."""
    monkeypatch.setattr("app.bot.keyboards.APP_URL", "https://example.com/app")
    session = reset_session(50)
    session.photos = ["a", "b"]
    urls = _webapp_urls(panel_keyboard(session))
    assert urls == ["https://example.com/app?from=chat"]


def test_constructor_keyboard_with_photos_has_from_chat(monkeypatch):
    """constructor_keyboard с фото в сессии — тоже с ?from=chat (FIX-6)."""
    monkeypatch.setattr("app.bot.keyboards.APP_URL", "https://example.com/app")
    session = reset_session(51)
    session.photos = ["x"]
    assert _webapp_urls(constructor_keyboard(session)) == ["https://example.com/app?from=chat"]
    # без фото — обычный URL, импортировать нечего
    assert _webapp_urls(constructor_keyboard(reset_session(52))) == ["https://example.com/app"]
    assert _webapp_urls(constructor_keyboard()) == ["https://example.com/app"]


def test_webapp_url_helper(monkeypatch):
    monkeypatch.setattr("app.bot.keyboards.APP_URL", "https://example.com/app")
    assert webapp_url() == "https://example.com/app"
    assert webapp_url(from_chat=True) == "https://example.com/app?from=chat"


def test_generate_from_webapp_deletes_chat_panel():
    """После успешной отправки из Mini App панель чата удаляется вместе с сессией (FIX-6)."""
    from fastapi.testclient import TestClient

    from app.main import app
    from app.storage import cleanup_jobs

    cleanup_jobs(now=10**12)
    reset_session(53)
    session = get_session(53)
    session.photos = ["chat-photo-1"]
    session.panel_msg_id = 555

    client = TestClient(app)
    with (
        mock.patch("app.api.webapp.submit_job"),
        mock.patch("app.bot.bot.send_message") as send,
        mock.patch("app.bot.bot.delete_message") as delete,
    ):
        send.return_value = mock.Mock(message_id=77)
        response = client.post(
            "/api/generate_webapp",
            data={"chat_id": 53, "caption": "Из конструктора", "is_color": "false", "from_chat": "true"},
            files=[("files", ("a.jpg", b"jpegdata", "image/jpeg"))],
        )

    assert response.json()["success"] is True
    delete.assert_called_once_with(53, 555), "панель чата должна быть удалена (FIX-6)"
    assert get_session(53).photos == [], "сессия чата сброшена"
    assert get_session(53).panel_msg_id is None
    cleanup_jobs(now=10**12)


def test_generate_without_from_chat_keeps_chat_session():
    """Редактор открыт не из чата → фото, собранные в чате, не трогаем (v3.3)."""
    from fastapi.testclient import TestClient

    from app.main import app
    from app.storage import cleanup_jobs

    reset_session(54)
    session = get_session(54)
    session.photos = ["chat-photo-1"]
    session.panel_msg_id = 556
    client = TestClient(app)
    with (
        mock.patch("app.api.webapp.submit_job"),
        mock.patch("app.bot.bot.send_message", return_value=mock.Mock(message_id=78)),
        mock.patch("app.bot.bot.delete_message") as delete,
    ):
        response = client.post(
            "/api/generate_webapp",
            data={"chat_id": 54, "caption": "", "is_color": "false"},
            files=[("files", ("a.jpg", b"jpegdata", "image/jpeg"))],
        )
    assert response.json()["success"] is True
    delete.assert_not_called()
    assert get_session(54).photos == ["chat-photo-1"]
    cleanup_jobs(now=10**12)
    reset_session(54)
