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


DRAG_SCREENS = ("web/src/screens/Grid.tsx", "web/src/screens/PdfEditor.tsx")


def test_drag_listeners_are_bound_only_to_the_handle():
    """Перетаскивание стартует только с ручки: квадратик на плитке, плашка на карточке.

    Если развесить ``listeners`` и ``touch-action: none`` на всю карточку, свайп по
    ней тянет карточку вместо прокрутки списка.
    """
    for name in DRAG_SCREENS:
        source = (PROJECT_ROOT / name).read_text(encoding="utf-8")
        handles = re.findall(r"<[a-z]+\b[^>]*ref=\{setActivatorNodeRef\}[^>]*>", source)
        assert len(handles) == 1, f"{name}: ожидается ровно одна ручка перетаскивания"
        assert "{...listeners}" in handles[0], f"{name}: listeners должны стоять на ручке"
        assert "touch-none" in handles[0], f"{name}: без touch-action: none ручка не удержит свайп"
        assert source.count("{...listeners}") == 1, f"{name}: listeners есть и вне ручки"
