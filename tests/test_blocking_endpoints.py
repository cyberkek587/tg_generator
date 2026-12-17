"""FIX-7: блокирующие эндпоинты не останавливают event loop.

Раньше ``chat_photo``, ``chat_draft`` и ``generate_webapp`` были
``async def`` с блокирующими ``bot.get_file`` / ``requests.get`` /
PIL-ресайз / ``bot.send_message`` внутри: импорт 20 фото из чата
последовательно держал event loop, и вебхук не отвечал.

Тест: два параллельных запроса через ``httpx.AsyncClient`` +
``ASGITransport`` — пока один запрос «спит» в блокирующем коде,
``/healthz`` обязан ответить быстрее 200 мс.
"""

import asyncio
import io
import time
from unittest import mock

import httpx
from PIL import Image

from app.bot.sessions import reset_session
from app.main import app


def _tiny_jpeg() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (40, 30), (10, 120, 220)).save(buffer, format="JPEG")
    return buffer.getvalue()


def test_healthz_fast_while_chat_photo_is_slow(monkeypatch):
    """Медленный (sleep 1 c) chat_photo не блокирует /healthz (FIX-7)."""
    from app.bot import bot as bot_instance

    chat_id = 60
    reset_session(chat_id)

    def slow_get_file(file_id):
        time.sleep(1.0)  # «кольно» медленный Telegram
        return type("FileInfo", (), {"file_path": "photos/x.jpg"})()

    monkeypatch.setattr(bot_instance, "get_file", slow_get_file)
    monkeypatch.setattr("app.api.webapp.download_file_from_telegram", lambda path: _tiny_jpeg())

    async def scenario():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            t0 = time.perf_counter()
            photo_task = asyncio.create_task(client.get(f"/api/chat_photo/fid{chat_id}?size=thumb"))
            # даём запросу войти в обработчик
            await asyncio.sleep(0.2)
            health_started = time.perf_counter()
            health = await client.get("/healthz")
            health_latency = time.perf_counter() - health_started
            # Итог, включая «прогрев»: если event loop стоял, sleep(0.2)
            # растянется до конца блокировки и total это увидит
            total = time.perf_counter() - t0
            photo = await photo_task
        return health, health_latency, total, photo

    health, health_latency, total, photo = asyncio.run(scenario())

    assert health.status_code == 200, "/healthz обязан отвечать во время импорта фото"
    assert health_latency < 0.2, f"/healthz ждал {health_latency:.3f}s — event loop заблокирован (FIX-7)"
    assert total < 0.5, (
        f"пара запросов заняла {total:.3f}s — блокирующий chat_photo держал event loop (FIX-7)"
    )
    assert photo.status_code == 200
    assert photo.content.startswith(b"\xff\xd8\xff")
    reset_session(chat_id)


def test_healthz_fast_while_generate_sends_placeholder(monkeypatch):
    """Медленный bot.send_message в /api/generate_webapp не блокирует /healthz (FIX-7)."""
    from app.storage import cleanup_jobs

    cleanup_jobs(now=10**12)

    def slow_send(chat_id, text, **kwargs):
        time.sleep(0.6)
        return mock.Mock(message_id=42)

    monkeypatch.setattr("app.bot.bot.send_message", slow_send)
    monkeypatch.setattr("app.api.webapp.submit_job", lambda *args, **kwargs: None)

    async def scenario():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            t0 = time.perf_counter()
            gen_task = asyncio.create_task(
                client.post(
                    "/api/generate_webapp",
                    data={"chat_id": 61, "caption": "Тест", "is_color": "false"},
                    files=[("files", ("a.jpg", _tiny_jpeg(), "image/jpeg"))],
                )
            )
            await asyncio.sleep(0.2)  # отправка уже внутри slow_send
            health_started = time.perf_counter()
            health = await client.get("/healthz")
            health_latency = time.perf_counter() - health_started
            total = time.perf_counter() - t0
            gen = await gen_task
        return health, health_latency, total, gen

    health, health_latency, total, gen = asyncio.run(scenario())

    assert gen.status_code == 200
    assert gen.json()["success"] is True
    assert health.status_code == 200
    assert health_latency < 0.2, f"/healthz ждал {health_latency:.3f}s — send_message блокировал loop (FIX-7)"
    assert total < 0.5, f"пара запросов заняла {total:.3f}s — send_message блокировал loop (FIX-7)"
    cleanup_jobs(now=10**12)
