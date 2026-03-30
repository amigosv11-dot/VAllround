"""
Главная точка входа воркера.
Запускает health-сервер (8080) + task_receiver (8081) + цикл обработки.

Запуск: python3 -m src.worker.main
"""

import asyncio
import logging
from src.core.health import start_health_server
from src.core.firestore import write_doc, log_event
from src.worker.task_receiver import start_task_receiver, set_current_task, increment_processed
from src.worker.vision import process_pdf_from_url, ask_gemini

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# Очередь задач
task_queue: asyncio.Queue = asyncio.Queue(maxsize=100)


async def process_task(task: dict):
    """Обработать одну задачу из очереди."""
    task_type = task.get("type", "ocr")
    payload = task.get("payload", {})

    logger.info(f"[WORKER] Обработка задачи: {task_type}")
    set_current_task(task)

    try:
        if task_type == "ocr":
            # PDF OCR через Gemini Vision
            pdf_url = payload.get("url", "")
            prompt = payload.get("prompt")
            if not pdf_url:
                logger.warning("[WORKER] Задача OCR без URL — пропускаю")
                return

            result = await process_pdf_from_url(pdf_url, prompt)

            # Записываем результат в Firestore
            doc_data = {
                "type": task_type,
                "url": pdf_url,
                "result": result["text"][:5000],  # Ограничиваем размер
                "model": result["model"],
                "status": result["status"],
                "received_at": task.get("received_at", ""),
            }
            await write_doc("tasks", None, doc_data)
            await log_event("task_completed", {"type": task_type, "status": result["status"]})

        elif task_type == "chat":
            # Текстовый запрос к Gemini
            question = payload.get("question", "")
            model = payload.get("model")
            if not question:
                return

            result = await ask_gemini(question, model)
            logger.info(f"[WORKER] Чат-ответ: {result['text'][:100]}...")

        else:
            logger.warning(f"[WORKER] Неизвестный тип задачи: {task_type}")

    except Exception as e:
        logger.error(f"[WORKER] Ошибка обработки: {e}")
        await log_event("task_error", {"type": task_type, "error": str(e)})
    finally:
        set_current_task(None)
        increment_processed()


async def worker_loop():
    """Бесконечный цикл: берёт задачи из очереди и обрабатывает."""
    logger.info("[WORKER] Цикл обработки задач запущен")
    while True:
        task = await task_queue.get()
        try:
            await process_task(task)
        except Exception as e:
            logger.error(f"[WORKER] Необработанное исключение: {e}")
        finally:
            task_queue.task_done()


async def main():
    """Точка входа: запуск всех компонентов воркера."""
    print("=" * 50)
    print("  VAllround Worker v3.0")
    print("=" * 50)

    # 1. Health-сервер на порту 8080
    await start_health_server(role="worker", queue=task_queue)

    # 2. Task receiver на порту 8081
    await start_task_receiver(task_queue)

    # 3. Цикл обработки задач
    await worker_loop()


if __name__ == "__main__":
    asyncio.run(main())
