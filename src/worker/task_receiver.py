"""
HTTP-сервер приёма задач (aiohttp, порт 8081).
POST /task  — принять задачу в очередь.
GET  /status — размер очереди, текущая задача.
"""

import asyncio
import json
import logging
from datetime import datetime, timezone
from aiohttp import web
from src.config.settings import TASK_PORT

logger = logging.getLogger(__name__)

# Ссылки устанавливаются при запуске через set_receiver_context()
_task_queue: asyncio.Queue | None = None
_current_task: dict | None = None
_processed_count: int = 0


def set_receiver_context(queue: asyncio.Queue):
    """Привязать очередь задач к receiver."""
    global _task_queue
    _task_queue = queue


def set_current_task(task: dict | None):
    """Обновить текущую (обрабатываемую) задачу."""
    global _current_task
    _current_task = task


def increment_processed():
    """Увеличить счётчик обработанных задач."""
    global _processed_count
    _processed_count += 1


async def task_handler(request: web.Request) -> web.Response:
    """
    POST /task — принять задачу.
    Ожидаемый JSON: {"type": "ocr"|"chat", "payload": {...}, "priority": 0-9}
    """
    if _task_queue is None:
        return web.json_response({"error": "Воркер не инициализирован"}, status=503)

    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"error": "Невалидный JSON"}, status=400)

    task_type = body.get("type", "ocr")
    payload = body.get("payload", {})
    priority = body.get("priority", 5)

    task = {
        "type": task_type,
        "payload": payload,
        "priority": priority,
        "received_at": datetime.now(timezone.utc).isoformat(),
        "status": "queued",
    }

    await _task_queue.put(task)
    queue_size = _task_queue.qsize()

    logger.info(f"[RECEIVER] Задача '{task_type}' добавлена в очередь ({queue_size} в очереди)")

    return web.json_response({
        "status": "accepted",
        "queue_size": queue_size,
        "task": task,
    })


async def status_handler(request: web.Request) -> web.Response:
    """GET /status — состояние воркера."""
    return web.json_response({
        "queue_size": _task_queue.qsize() if _task_queue else 0,
        "current_task": _current_task,
        "processed_total": _processed_count,
    })


async def start_task_receiver(queue: asyncio.Queue):
    """Запуск HTTP-сервера приёма задач на порту 8081."""
    set_receiver_context(queue)

    app = web.Application()
    app.router.add_post("/task", task_handler)
    app.router.add_get("/status", status_handler)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", TASK_PORT)
    await site.start()
    print(f"[TASK_RECEIVER] Сервер запущен на порту {TASK_PORT}")
    return runner
