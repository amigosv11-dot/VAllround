import asyncio
import logging
from src.worker.vision import ask_gemini, VISION_MODEL
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback):
        self._stop_event = asyncio.Event()
        self._task = None
        self.send_message_callback = send_message_callback

    async def start(self):
        if self._task and not self._task.done():
            logger.warning("ParserDaemon is already running.")
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._run_loop())
        await self._safe_send_message("🟢 Парсинг запущен.")

    async def stop(self):
        self._stop_event.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _safe_send_message(self, text):
        try:
            await self.send_message_callback(text)
        except Exception as e:
            logger.error(f"[DAEMON] Error sending message: {e}")

    async def _run_loop(self):
        try:
            prompt = "Тебе дано разрешение на запуск скриптов. Собери свежую информацию, парсинг и серфинг."
            while not self._stop_event.is_set():
                try:
                    # Run Gemini
                    gemini_result = await asyncio.wait_for(
                        ask_gemini(prompt, model=VISION_MODEL),
                        timeout=300
                    )

                    if self._is_quota_error(gemini_result):
                        await self._safe_send_message("⚠️ Квота Gemini исчерпана. Жду 5 часов...")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=18000)
                        except asyncio.TimeoutError:
                            pass
                        continue

                    # Run Claude
                    claude_result = await asyncio.wait_for(
                        ask_claude(prompt, model="claude-3-opus-20240229"),
                        timeout=300
                    )

                    if self._is_quota_error(claude_result):
                        await self._safe_send_message("⚠️ Квота Claude исчерпана. Жду 5 часов...")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=18000)
                        except asyncio.TimeoutError:
                            pass
                        continue

                    # Process result
                    logger.info("Daemon cycle complete")

                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=10)
                    except asyncio.TimeoutError:
                        pass

                except asyncio.TimeoutError:
                    logger.warning("Model call timed out, retrying next cycle")
                except Exception as e:
                    logger.error(f"Error in daemon loop: {e}")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=10)
                    except asyncio.TimeoutError:
                        pass
        finally:
            await self._safe_send_message("🔴 Парсинг остановлен.")

    def _is_quota_error(self, result):
        if isinstance(result, str):
            res_str = result.lower()
            return "quota" in res_str or "429" in res_str
        elif isinstance(result, dict):
            status = result.get("status", "")
            error = str(result.get("error", "")).lower()
            return status == "error" and ("quota" in error or "429" in error)
        return False
