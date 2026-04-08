import asyncio
import logging
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self):
        self.is_running = False
        self._task = None
        self.interval = 5 * 60 * 60  # 5 hours in seconds

    async def start(self):
        if self.is_running:
            return
        self.is_running = True
        self._task = asyncio.create_task(self._run())
        logger.info("[DAEMON] Parser daemon started.")

    async def stop(self):
        if not self.is_running:
            return
        self.is_running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info("[DAEMON] Parser daemon stopped.")

    async def _run(self):
        prompt = (
            "Начни парсинг/сёрфинг. У тебя есть разрешение на запуск скриптов. "
            "Работай до конца квоты."
        )

        while self.is_running:
            logger.info("[DAEMON] Initiating a new cycle of parsing/surfing.")

            # Start Gemini Flash
            logger.info("[DAEMON] Calling Gemini Flash...")
            try:
                # Add timeout to handle hanging
                gemini_result = await asyncio.wait_for(
                    ask_gemini(question=prompt, model="gemini-2.0-flash"),
                    timeout=300.0  # 5 minutes timeout
                )
                logger.info(f"[DAEMON] Gemini response status: {gemini_result.get('status')}")
            except asyncio.TimeoutError:
                logger.warning("[DAEMON] Gemini request timed out (hanging). Restarting/skipping.")
            except Exception as e:
                logger.error(f"[DAEMON] Gemini request error: {e}")

            # Start Claude Opus
            logger.info("[DAEMON] Calling Claude Opus...")
            try:
                # Add timeout to handle hanging
                claude_result = await asyncio.wait_for(
                    ask_claude(question=prompt, model="claude-opus-4"),
                    timeout=300.0  # 5 minutes timeout
                )
                logger.info(f"[DAEMON] Claude response status: {claude_result.get('status')}")
            except asyncio.TimeoutError:
                logger.warning("[DAEMON] Claude request timed out (hanging). Restarting/skipping.")
            except Exception as e:
                logger.error(f"[DAEMON] Claude request error: {e}")

            logger.info(f"[DAEMON] Cycle completed. Sleeping for {self.interval} seconds.")

            # Sleep until next interval or cancelled
            try:
                # Sleep in short chunks to allow faster stopping
                slept = 0
                while slept < self.interval and self.is_running:
                    await asyncio.sleep(5)
                    slept += 5
            except asyncio.CancelledError:
                break
