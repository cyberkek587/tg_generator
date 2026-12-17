"""Сессии: блокировка «одна сборка на чат» и TTL."""

import time

from app.bot.sessions import (
    cleanup_expired,
    end_build,
    get_session,
    reset_session,
    try_begin_build,
)


def test_build_lock_is_exclusive_per_chat():
    assert try_begin_build(101) is True
    assert try_begin_build(101) is False
    end_build(101)
    assert try_begin_build(101) is True
    end_build(101)


def test_build_lock_is_per_chat():
    assert try_begin_build(201) is True
    assert try_begin_build(202) is True
    end_build(201)
    end_build(202)


def test_session_is_reused_within_ttl():
    first = get_session(301)
    first.photos.append("file_id")
    assert get_session(301).photos == ["file_id"]


def test_session_expires_after_ttl():
    session = get_session(302)
    session.photos.append("old")
    future = time.time() + 25 * 3600
    assert cleanup_expired(now=future) >= 1
    assert get_session(302).photos == []


def test_reset_clears_photos():
    session = get_session(303)
    session.photos.append("x")
    session.title = "Тест"
    reset_session(303)
    assert get_session(303).photos == []
    assert get_session(303).title is None


def test_reset_keeps_same_object():
    """v3.3: сброс на месте — ссылки таймеров и задач остаются валидными."""
    session = get_session(304)
    session.photos.append("x")
    assert reset_session(304) is session
    assert get_session(304) is session
    assert session.photos == []
