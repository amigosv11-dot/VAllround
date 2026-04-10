import asyncio
import logging
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self):
        self.is_running = False
        self.task = None
        self.interval = 5 * 3600  # 5 hours in seconds
        self.claude_prompt = "Пропарси данные и выполни серфинг. Тебе разрешено запускать скрипты."
        self.gemini_prompt = "Пропарси данные и выполни серфинг. Тебе разрешено запускать скрипты."

    async def start(self):
        if not self.is_running:
            self.is_running = True
            self.task = asyncio.create_task(self._run_loop())
            logger.info("ParserDaemon started")

    async def stop(self):
        if self.is_running:
            self.is_running = False
            if self.task:
                self.task.cancel()
            logger.info("ParserDaemon stopped")

    async def _run_loop(self):
        while self.is_running:
            logger.info("ParserDaemon: Starting new parsing/surfing cycle")
            try:
                await self._run_cycle()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error in ParserDaemon cycle: {e}")

            try:
                await asyncio.sleep(self.interval)
            except asyncio.CancelledError:
                break

    async def _run_cycle(self):
        claude_task = asyncio.create_task(self._run_model_until_quota("claude", "claude-3-opus-20240229", self.claude_prompt))
        gemini_task = asyncio.create_task(self._run_model_until_quota("gemini", "gemini-1.5-flash", self.gemini_prompt))

        await asyncio.gather(claude_task, gemini_task, return_exceptions=True)

    async def _run_model_until_quota(self, model_type: str, model_name: str, prompt: str):
        while self.is_running:
            try:
                async with asyncio.timeout(300):
                    if model_type == "claude":
                        res = await ask_claude(prompt, model=model_name)
                    else:
                        res = await ask_gemini(prompt, model=model_name)

                if res.get("status") == "error":
                    error_msg = str(res.get('error', '')).lower()
                    if 'quota' in error_msg or '429' in error_msg:
                        logger.warning(f"Quota ended for {model_name}: {res.get('error')}")
                    else:
                        logger.warning(f"Error for {model_name}: {res.get('error')}")
                    break

                logger.info(f"{model_name} executed successfully. Result length: {len(res.get('text', ''))}")

            except asyncio.TimeoutError:
                logger.warning(f"Timeout (hang) detected for {model_name}. Restarting task...")
                continue
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Unexpected error for {model_name}: {e}")
                break

daemon = ParserDaemon()
