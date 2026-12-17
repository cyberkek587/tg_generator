"""Вебхук: быстрый ответ и обработка вне event loop."""

import threading
from unittest import mock

from fastapi.testclient import TestClient

from app.bot import bot
from app.main import app


def _update_payload():
    return {
        "update_id": 1,
        "message": {
            "message_id": 5,
            "from": {"id": 42, "is_bot": False, "first_name": "A"},
            "chat": {"id": 42, "type": "private"},
            "date": 0,
            "text": "/start",
        },
    }


def test_webhook_returns_200_and_processes_off_loop():
    seen_threads = []

    def fake_process(updates):
        seen_threads.append(threading.current_thread().name)

    client = TestClient(app)
    with mock.patch.object(bot, "process_new_updates", side_effect=fake_process):
        response = client.post(
            "/webhook",
            json=_update_payload(),
            headers={"Content-Type": "application/json"},
        )

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert seen_threads
    assert seen_threads[0] != "MainThread"


def test_webhook_rejects_wrong_content_type():
    client = TestClient(app)
    response = client.post("/webhook", content=b"{}", headers={"Content-Type": "text/plain"})
    assert response.status_code == 403


def test_webhook_survives_empty_update():
    client = TestClient(app)
    response = client.post("/webhook", json={}, headers={"Content-Type": "application/json"})
    assert response.status_code == 200
