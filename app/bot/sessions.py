"""In-memory сессии чатов.

Сессия живёт в памяти процесса (внешней БД нет по условию задачи).

v3.3: объект сессии чата никогда не подменяется — сброс очищает его на месте.
Раньше ``reset_session`` создавал новый объект, а таймеры альбомов, фоновые
задачи и хендлеры продолжали писать в старый: фото «уходили в другую сессию».
Все изменения сессии делаются под ``chat_state_lock``. Флаг ``building`` теперь
с отметкой времени и считается устаревшим через ``BUILD_STALE_SECONDS``, а
любой сброс (/new, /cancel, «Сбросить») его снимает — чат не может «зависнуть».
"""

import threading
import time
from dataclasses import dataclass, field, fields

from app.config import DEFAULT_COLOR, DEFAULT_PER_PAGE

SESSION_TTL_SECONDS = 24 * 60 * 60
BUILD_STALE_SECONDS = 10 * 60


@dataclass
class Session:
    """Данные одного чата: фото, заголовок и настройки отчёта."""

    photos: list[str] = field(default_factory=list)  # file_id по порядку
    title: str | None = None
    color: bool = DEFAULT_COLOR
    per_page: int = DEFAULT_PER_PAGE
    panel_msg_id: int | None = None
    prompt_msg_id: int | None = None  # сообщение «Напишите заголовок»
    awaiting_title: bool = False
    updated_at: float = field(default_factory=time.time)

    # Альбом: media_group_id -> [(message_id, file_id, caption)]
    albums: dict[str, list[tuple[int, str, str | None]]] = field(default_factory=dict)
    album_timer: threading.Timer | None = None
    panel_timer: threading.Timer | None = None
    # Последний message_id в чате: панель должна быть ниже него.
    last_seen_message_id: int = 0
    building: bool = False
    building_since: float = 0.0

    def cancel_timers(self) -> None:
        for timer in (self.album_timer, self.panel_timer):
            if timer is not None:
                timer.cancel()
        self.album_timer = None
        self.panel_timer = None

    def clear(self) -> None:
        """Сбрасывает отчёт на месте (тот же объект). ``last_seen_message_id`` сохраняется."""
        self.cancel_timers()
        last_seen = self.last_seen_message_id
        fresh = Session()
        for item in fields(self):
            setattr(self, item.name, getattr(fresh, item.name))
        self.last_seen_message_id = last_seen


_sessions: dict[int, Session] = {}
_sessions_guard = threading.RLock()
_chat_locks: dict[int, threading.Lock] = {}
_chat_locks_guard = threading.Lock()
_state_locks: dict[int, threading.RLock] = {}
_state_locks_guard = threading.Lock()


def get_session(chat_id: int) -> Session:
    """Возвращает сессию чата, создавая её при первом обращении."""
    now = time.time()
    with _sessions_guard:
        session = _sessions.get(chat_id)
        if session is None:
            session = Session()
            _sessions[chat_id] = session
        elif now - session.updated_at > SESSION_TTL_SECONDS:
            session.clear()
        session.updated_at = now
        return session


def reset_session(chat_id: int) -> Session:
    """Сбрасывает сессию чата к начальному состоянию — на месте, без замены объекта."""
    with chat_state_lock(chat_id):
        session = get_session(chat_id)
        session.clear()
        return session


def drop_session(chat_id: int) -> None:
    """Полностью удаляет сессию чата."""
    with _sessions_guard:
        session = _sessions.pop(chat_id, None)
    if session is not None:
        session.cancel_timers()


def cleanup_expired(now: float | None = None) -> int:
    """Удаляет протухшие сессии. Вызывается в фоновой уборке."""
    now = time.time() if now is None else now
    removed = 0
    with _sessions_guard:
        for chat_id in list(_sessions):
            session = _sessions[chat_id]
            if now - session.updated_at > SESSION_TTL_SECONDS:
                session.cancel_timers()
                _sessions.pop(chat_id, None)
                removed += 1
    return removed


def chat_state_lock(chat_id: int) -> threading.RLock:
    """Блокировка изменений сессии чата (реентерабельная)."""
    with _state_locks_guard:
        lock = _state_locks.get(chat_id)
        if lock is None:
            lock = threading.RLock()
            _state_locks[chat_id] = lock
        return lock


# Совместимость со старым именем (FIX-14)
panel_lock = chat_state_lock


def chat_lock(chat_id: int) -> threading.Lock:
    """Возвращает блокировку «одна сборка на чат»."""
    with _chat_locks_guard:
        lock = _chat_locks.get(chat_id)
        if lock is None:
            lock = threading.Lock()
            _chat_locks[chat_id] = lock
        return lock


def try_begin_build(chat_id: int) -> bool:
    """Пытается занять слот сборки чата. ``False`` — сборка уже идёт."""
    return chat_lock(chat_id).acquire(blocking=False)


def end_build(chat_id: int) -> None:
    """Освобождает слот сборки чата (если он был занят)."""
    lock = _chat_locks.get(chat_id)
    if lock is not None and lock.locked():
        lock.release()


def mark_building(session: Session, value: bool) -> None:
    session.building = value
    session.building_since = time.time() if value else 0.0


def is_building(chat_id: int, session: Session) -> bool:
    """Идёт ли сборка: реальная блокировка или свежий флаг (устаревший флаг игнорируется)."""
    if chat_lock(chat_id).locked():
        return True
    return session.building and time.time() - session.building_since < BUILD_STALE_SECONDS
