"""
Health-сервер (aiohttp, порт 8080).
Отдаёт статус ноды: роль, аптайм, размер очереди.
Запускается как фоновый asyncio-таск.
"""

import time
import asyncio
from aiohttp import web
from src.config.settings import HEALTH_PORT

# Глобальные переменные — устанавливаются при запуске
_start_time: float = 0.0
_role: str = "unknown"
_queue_ref: asyncio.Queue | None = None


def set_health_context(role: str, queue: asyncio.Queue | None = None):
    """Установить контекст для health-эндпоинта."""
    global _start_time, _role, _queue_ref
    _start_time = time.time()
    _role = role
    _queue_ref = queue


async def health_handler(request: web.Request) -> web.Response:
    """GET /health — статус ноды."""
    uptime = int(time.time() - _start_time) if _start_time else 0
    data = {
        "status": "ok",
        "role": _role,
        "uptime_seconds": uptime,
        "queue_size": _queue_ref.qsize() if _queue_ref else 0,
    }
    return web.json_response(data)


async def ready_handler(request: web.Request) -> web.Response:
    """GET /ready — готовность к приёму задач."""
    return web.json_response({"ready": True})


async def start_health_server(role: str, queue: asyncio.Queue | None = None):
    """Запуск health-сервера на порту 8080 как asyncio-таск."""
    set_health_context(role, queue)

    app = web.Application()
    app.router.add_get("/health", health_handler)
    app.router.add_get("/ready", ready_handler)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", HEALTH_PORT)
    await site.start()
    print(f"[HEALTH] Сервер запущен на порту {HEALTH_PORT} (роль: {role})")
    return runner  # Сохранить для корректного завершения
