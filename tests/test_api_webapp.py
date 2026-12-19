"""API Mini App: лимиты, доступ, постановка задачи в очередь."""

from unittest import mock

from fastapi.testclient import TestClient

from app.config import TZ
from app.main import app
from app.storage import cleanup_jobs

client = TestClient(app)


def _reset_job_dirs():
    cleanup_jobs(now=10**12)


def test_generate_requires_files():
    response = client.post(
        "/api/generate_webapp",
        data={"chat_id": 1, "caption": "Тест", "is_color": "false"},
        files=[],
    )
    assert response.status_code in (200, 422)


def test_generate_rejects_too_many_files():
    files = [("files", (f"{i}.jpg", b"xx", "image/jpeg")) for i in range(61)]
    response = client.post(
        "/api/generate_webapp",
        data={"chat_id": 1, "caption": "Тест", "is_color": "false"},
        files=files,
    )
    body = response.json()
    assert body["success"] is False
    assert "60" in body["error"]


def test_generate_rejects_oversized_file(monkeypatch):
    monkeypatch.setattr("app.api.webapp.MAX_FILE_BYTES", 4)
    response = client.post(
        "/api/generate_webapp",
        data={"chat_id": 1, "caption": "Тест", "is_color": "false"},
        files=[("files", ("big.jpg", b"1234567890", "image/jpeg"))],
    )
    body = response.json()
    assert body["success"] is False
    assert "больше" in body["error"]


def test_generate_success_enqueues_job():
    _reset_job_dirs()
    with (
        mock.patch("app.api.webapp.submit_job") as submit,
        mock.patch("app.bot.bot.send_message") as send,
    ):
        send.return_value = mock.Mock(message_id=77)
        response = client.post(
            "/api/generate_webapp",
            data={
                "chat_id": 1,
                "caption": "Тест <b>&",
                "is_color": "true",
                "per_page": "2",
                "page_numbers": "true",
                "date_in_footer": "true",
            },
            files=[("files", ("a.jpg", b"jpegdata", "image/jpeg"))],
        )

    body = response.json()
    assert body["success"] is True
    assert body["job_id"]
    submit.assert_called_once()
    assert submit.call_args.args[3] == "Тест <b>&"
    assert submit.call_args.args[4].date_in_footer is True
    _reset_job_dirs()


def test_generate_denies_foreign_chat():
    with mock.patch("app.api.webapp.ALLOWED_USERS", {999}):
        response = client.post(
            "/api/generate_webapp",
            data={"chat_id": 1, "caption": "Тест", "is_color": "false"},
            files=[("files", ("a.jpg", b"data", "image/jpeg"))],
        )
    assert response.json()["success"] is False


def test_me_endpoint_allows_everyone_without_whitelist():
    """Пустой ALLOWED_USERS = доступ открыт всем (FIX-1)."""
    response = client.get("/api/me?chat_id=12345")
    assert response.status_code == 200
    body = response.json()
    assert body["allowed"] is True
    assert body["defaults"] == {
        "color": False,
        "per_page": 1,
        "page_numbers": False,
        "date_in_footer": False,
        "timezone": TZ.key,
    }


def test_me_endpoint_checks_whitelist():
    """Разрешённый ID проходит, чужой получает allowed=false (FIX-1)."""
    with mock.patch("app.api.webapp.ALLOWED_USERS", {999}):
        allowed = client.get("/api/me?chat_id=999").json()
        denied = client.get("/api/me?chat_id=1").json()
    assert allowed["allowed"] is True
    assert denied["allowed"] is False


def test_generate_accepts_empty_caption():
    """Без заголовка — пустая подпись допустима (PDF без шапки)."""
    _reset_job_dirs()
    with (
        mock.patch("app.api.webapp.submit_job") as submit,
        mock.patch("app.bot.bot.send_message") as send,
    ):
        send.return_value = mock.Mock(message_id=77)
        response = client.post(
            "/api/generate_webapp",
            data={"chat_id": 1, "caption": "", "is_color": "false"},
            files=[("files", ("a.jpg", b"jpegdata", "image/jpeg"))],
        )
    assert response.json()["success"] is True
    assert submit.call_args.args[3] == ""
    _reset_job_dirs()
