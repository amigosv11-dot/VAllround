import asyncio
import logging
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self):
        self.is_running = False
        self._task = None
        self.prompt = (
            "Парсинг и серфинг. Тебе дано разрешение на запуск скриптов...\n"
            "Выполни поиск свежей информации, сохрани нужные данные."
        )

    async def start(self):
        if self.is_running:
            return
        self.is_running = True
        self._task = asyncio.create_task(self._run_loop())
        logger.info("ParserDaemon started")

    async def stop(self):
        self.is_running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info("ParserDaemon stopped")

    async def _run_loop(self):
        while self.is_running:
            logger.info("Starting a new 5-hour cycle of parsing")
            try:
                await self._cycle()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error in cycle: {e}")

            if not self.is_running:
                break

            logger.info("Cycle finished, waiting 5 hours")
            try:
                await asyncio.sleep(5 * 3600)
            except asyncio.CancelledError:
                break

    async def _cycle(self):
        models = [
            ("claude", ask_claude, "claude-3-opus-20240229"),
            ("gemini", ask_gemini, "gemini-1.5-flash")
        ]

        while self.is_running:
            for name, func, model_name in models:
                if not self.is_running:
                    break

                logger.info(f"Asking {name} with model {model_name}")
                try:
                    result = await asyncio.wait_for(func(self.prompt, model=model_name), timeout=300)
                    result_str = str(result).lower()
                    if "quota" in result_str or "429" in result_str:
                        logger.warning(f"Quota exceeded for {name}. Stopping cycle.")
                        return  # Exit cycle and wait 5 hours

                except asyncio.TimeoutError:
                    logger.warning(f"Timeout asking {name}, hanging model query.")
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    e_str = str(e).lower()
                    if "quota" in e_str or "429" in e_str:
                        logger.warning(f"Quota exceeded exception for {name}: {e}. Stopping cycle.")
                        return
                    logger.error(f"Error asking {name}: {e}")

            # Short break between iterations within the same cycle to prevent spamming
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                raise
