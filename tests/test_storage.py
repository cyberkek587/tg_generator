"""Хранилище задач: фолбэк на tempdir при ошибке прав (FIX-9)."""

import os
from pathlib import Path

from app.storage import ensure_layout, job_dir


def test_ensure_layout_falls_back_to_tempdir_on_permission_error(monkeypatch, tmp_path):
    """Недоступный каталог задач не должен ронять процесс (FIX-9)."""
    monkeypatch.setattr("app.storage.JOBS_DIR", "/proc/definitely-not-writable/jobs")
    monkeypatch.setattr("app.storage.tempfile.gettempdir", lambda: str(tmp_path))

    result = ensure_layout()

    fallback = str(tmp_path / f"tg_generator_fallback_{os.getuid()}" / "jobs")
    assert result == fallback, "ensure_layout должен вернуть путь фолбэка"
    assert os.path.isdir(fallback), "каталог фолбэка должен быть создан"
    assert job_dir("abc") == os.path.join(fallback, "abc"), "job_dir должен использовать фолбэк"


def test_ensure_layout_returns_normal_dir_when_writable(tmp_path):
    """Обычный сценарий: каталог создаётся и возвращается как есть."""
    import app.storage as storage

    original = storage.JOBS_DIR
    try:
        storage.JOBS_DIR = str(tmp_path / "jobs")
        assert ensure_layout() == str(tmp_path / "jobs")
        assert os.path.isdir(str(tmp_path / "jobs"))
    finally:
        storage.JOBS_DIR = original


def test_fallback_survives_second_call(monkeypatch, tmp_path):
    """Повторный вызов после фолбэка не падает и не создаёт лишних каталогов."""
    monkeypatch.setattr("app.storage.JOBS_DIR", "/proc/definitely-not-writable/jobs")
    monkeypatch.setattr("app.storage.tempfile.gettempdir", lambda: str(tmp_path))

    first = ensure_layout()
    second = ensure_layout()
    assert first == second


def test_fallback_differs_from_primary_inside_tempdir(monkeypatch, tmp_path):
    """Как в контейнере: основной каталог лежит в tempdir и недоступен — фолбэк обязан быть другим (v3.2)."""
    locked = tmp_path / "tg_generator"
    locked.mkdir()
    monkeypatch.setattr("app.storage.JOBS_DIR", str(locked / "jobs"))
    monkeypatch.setattr("app.storage.tempfile.gettempdir", lambda: str(tmp_path))
    real_makedirs = os.makedirs

    def makedirs(path, *args, **kwargs):
        # сравниваем каталоги, а не префикс строки: «tg_generator_fallback» тоже начинается с «tg_generator»
        target = Path(path)
        if target == locked or locked in target.parents:
            raise PermissionError(13, "Permission denied", str(path))
        return real_makedirs(path, *args, **kwargs)

    monkeypatch.setattr("app.storage.os.makedirs", makedirs)
    result = ensure_layout()
    assert locked not in Path(result).parents
    assert os.path.isdir(result)
