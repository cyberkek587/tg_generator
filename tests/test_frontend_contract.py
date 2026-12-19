"""Контракт «фронт ↔ бэк»: каждый /api-путь из исходников Mini App
зарегистрирован в FastAPI (FIX-1).

Раньше фронт вызывал ``GET /api/me``, которого не было в бэкенде, и все
пользователи Mini App видели «Нет доступа». Тест парсит исходники фронта
регуляркой и сверяет пути с ``app.routes`` — забытым эндпоинтам больше
некуда спрятаться.
"""

import re
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_FILES = ("web/src/lib/api.ts", "web/src/App.tsx", "web/src/screens/PdfEditor.tsx")


def _frontend_api_paths() -> set[str]:
    """Собирает все ``/api/...``-пути из исходников фронтенда."""
    paths: set[str] = set()
    for name in FRONTEND_FILES:
        source = (PROJECT_ROOT / name).read_text(encoding="utf-8")
        paths |= set(re.findall(r"/api/[a-z_]+", source))
    return paths


def test_all_frontend_api_paths_are_registered():
    paths = _frontend_api_paths()
    assert paths, "в исходниках фронтенда не найдено ни одного /api-пути"
    registered = {getattr(route, "path", "") for route in app.routes}
    missing = [
        path
        for path in sorted(paths)
        if not any(route == path or route.startswith(path + "/") for route in registered)
    ]
    assert not missing, f"фронт вызывает эндпоинты, которых нет в бэкенде: {missing}"


def test_me_is_registered_and_quick():
    """/api/me отвечает 200 и не требует ничего, кроме chat_id."""
    client = TestClient(app)
    response = client.get("/api/me?chat_id=1")
    assert response.status_code == 200
    assert response.json()["allowed"] is True


def test_pdf_editor_api_routes_are_registered():
    registered = {getattr(route, "path", "") for route in app.routes}
    assert "/api/pdf_editor" in registered
    assert "/api/pdf_editor/{page_index}" in registered
    assert "/api/pdf_editor/finish" in registered
