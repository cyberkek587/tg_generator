""" Shim: прежняя точка входа для Render (на случай своей команды запуска)."""

from app.main import app

__all__ = ["app"]
