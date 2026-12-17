"""Smoke-тесты: приложение импортируется и отвечает без сети."""

from unittest import mock

from fastapi.testclient import TestClient

from app.main import app


def test_app_imports():
    assert app is not None


def test_routes_registered():
    paths = {getattr(route, "path", "") for route in app.routes}
    assert "/" in paths
    assert "/webhook" in paths
    assert "/app" in paths
    assert "/api/generate_webapp" in paths


def test_root_endpoint_responds_fast():
    # Без context manager: lifespan (и сеть Telegram) не запускается.
    client = TestClient(app)
    response = client.get("/")
    assert response.status_code == 200
    assert response.json()["status"] == "running"


def test_bot_calls_are_mocked():
    """Импорт не должен дёргать сеть: проверяем, что TeleBot не ходит в API."""
    with mock.patch("telebot.TeleBot.get_me") as get_me:
        from app.bot import bot

        assert bot is not None
        get_me.assert_not_called()
