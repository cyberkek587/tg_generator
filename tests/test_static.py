"""Статика Mini App, мост «чат → конструктор», healthz."""

import io
import os
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from app.bot.sessions import get_session, reset_session
from app.main import app

client = TestClient(app)


def test_app_index_is_not_cached():
    response = client.get("/app")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-cache"
    assert "<div id=\"root\"></div>" in response.text


def test_app_returns_503_when_bundle_is_missing(monkeypatch):
    """FIX-10: легаси-HTML удалён — без бандла честный 503 с подсказкой."""
    monkeypatch.setattr("app.api.webapp.DIST_DIR", "/definitely/not/a/real/dist")
    response = client.get("/app")
    assert response.status_code == 503
    assert "Mini App не собран" in response.text
    assert "npm run build" in response.text
    # ретро-интерфейс не должен возвращаться ни при каких условиях
    assert "Конструктор PDF" not in response.text
    assert "cropper" not in response.text.lower()


def test_legacy_html_is_gone_from_source():
    """FIX-10: ~350 строк легаси-HTML не должно оставаться в Python."""
    source = (Path(__file__).resolve().parent.parent / "app" / "api" / "webapp.py").read_text(
        encoding="utf-8"
    )
    assert "_LEGACY_APP_HTML" not in source, "легаси-HTML должен быть удалён (FIX-10)"
    assert "tailwindcss" not in source and "cropperjs" not in source


def test_assets_are_immutable():
    assets = os.path.join(os.path.dirname(os.path.dirname(__file__)), "web", "dist", "assets")
    if not os.path.isdir(assets):
        return
    name = next((item for item in os.listdir(assets) if item.endswith(".js")), None)
    if not name:
        return
    response = client.get(f"/app/assets/{name}")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "public, max-age=31536000, immutable"


def test_asset_path_traversal_is_rejected():
    response = client.get("/app/assets/..%2F..%2Fetc%2Fpasswd")
    assert response.status_code == 404


def test_preview_font_is_served_with_immutable_cache(monkeypatch, tmp_path):
    font_dir = tmp_path / "fonts"
    font_dir.mkdir()
    font = font_dir / "DejaVuSans-Bold.ttf"
    font.write_bytes(b"font-data")
    monkeypatch.setattr("app.api.webapp.DIST_DIR", str(tmp_path))

    response = client.get("/app/fonts/DejaVuSans-Bold.ttf")

    assert response.status_code == 200
    assert response.content == b"font-data"
    assert response.headers["content-type"].startswith("font/ttf")
    assert response.headers["cache-control"] == "public, max-age=31536000, immutable"


def test_font_path_traversal_is_rejected():
    response = client.get("/app/fonts/..%2F..%2Fetc%2Fpasswd")
    assert response.status_code == 404


def test_healthz():
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"ok": True}


def test_chat_draft_returns_session_photos():
    reset_session(31)
    session = get_session(31)
    session.photos = ["aaa", "bbb"]
    response = client.get("/api/chat_draft?chat_id=31")
    assert response.status_code == 200
    body = response.json()
    assert [item["id"] for item in body] == ["aaa", "bbb"]
    assert body[0]["thumb_url"].startswith("/api/chat_photo/aaa?size=thumb")
    reset_session(31)


def test_chat_photo_proxy(monkeypatch):
    reset_session(32)
    get_session(32).photos = ["fid"]

    from app.bot import bot as bot_instance

    monkeypatch.setattr(bot_instance, "get_file", lambda file_id: type("F", (), {"file_path": "photos/x.jpg"})())
    buffer = io.BytesIO()
    Image.new("RGB", (40, 30), (10, 120, 220)).save(buffer, format="JPEG")
    monkeypatch.setattr("app.api.webapp.download_file_from_telegram", lambda path: buffer.getvalue())

    response = client.get("/api/chat_photo/fid?size=thumb")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/jpeg")
    assert response.content.startswith(b"\xff\xd8\xff")
    reset_session(32)


def test_chat_draft_denies_foreign_chat():
    import app.api.webapp as webapp

    original = webapp.ALLOWED_USERS
    webapp.ALLOWED_USERS = {999}
    try:
        response = client.get("/api/chat_draft?chat_id=1")
        assert response.json() == []
    finally:
        webapp.ALLOWED_USERS = original


def test_chat_session_returns_title_and_photos():
    reset_session(33)
    session = get_session(33)
    session.photos = ["aaa"]
    session.title = "Такса парк"
    body = client.get("/api/chat_session?chat_id=33").json()
    assert body["title"] == "Такса парк"
    assert [item["id"] for item in body["photos"]] == ["aaa"]
    reset_session(33)
