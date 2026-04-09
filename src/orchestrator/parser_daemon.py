import asyncio
import logging
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

PROMPT = "Парсинг и серфинг. Тебе разрешено запускать скрипты."

class ParserDaemon:
    def __init__(self):
        self.running = False
        self._task = None

    async def start(self):
        if self.running:
            return
        self.running = True
        self._task = asyncio.create_task(self._run_loop())
        logger.info("ParserDaemon запущен.")

    async def stop(self):
        self.running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info("ParserDaemon остановлен.")

    async def _run_loop(self):
        while self.running:
            try:
                logger.info("Запуск задач парсинга...")
                await asyncio.gather(
                    self._run_worker("claude", ask_claude, "claude-3-opus-20240229"),
                    self._run_worker("gemini", ask_gemini, "gemini-1.5-flash")
                )
                logger.info("Задачи завершены или квоты исчерпаны. Ожидание 5 часов.")
                await asyncio.sleep(18000)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Ошибка в цикле ParserDaemon: {e}")
                await asyncio.sleep(60)

    async def _run_worker(self, name: str, func, model: str):
        while self.running:
            try:
                logger.info(f"[{name}] Запуск запроса с таймаутом...")
                result = await asyncio.wait_for(func(PROMPT, model=model), timeout=300)

                # Проверка на исчерпание квоты
                if result.get("status") == "error":
                    error_msg = result.get("error", "").lower()
                    if "429" in error_msg or "quota" in error_msg or "rate limit" in error_msg:
                        logger.warning(f"[{name}] Квота исчерпана: {error_msg}")
                        break
                    else:
                        logger.error(f"[{name}] Ошибка: {error_msg}")
                else:
                    logger.info(f"[{name}] Успешный ответ (первые 100 символов): {result.get('text', '')[:100]}")

                # Небольшая пауза между запросами, чтобы не спамить
                await asyncio.sleep(5)

            except asyncio.TimeoutError:
                logger.warning(f"[{name}] Запрос завис (таймаут). Перезапуск...")
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"[{name}] Непредвиденная ошибка: {e}")
                await asyncio.sleep(10)
