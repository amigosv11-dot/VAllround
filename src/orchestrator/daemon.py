import asyncio
import logging
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback=None):
        self.send_message_callback = send_message_callback
        self._task = None
        self._stop_event = asyncio.Event()
        self.seen_urls = set()

    async def _safe_send_message(self, text: str):
        if self.send_message_callback:
            try:
                await self.send_message_callback(text)
            except Exception as e:
                logger.error(f"Failed to send message: {e}")

    async def _run_loop(self):
        try:
            while not self._stop_event.is_set():
                prompt = (
                    "Парси и серфи. У тебя есть permission to run scripts to parse and surf. "
                    "Сделай это по готовым промптам до конца квоты."
                )

                try:
                    # Claude Opus
                    claude_resp = await asyncio.wait_for(
                        ask_claude(prompt, model="claude-opus"),
                        timeout=120.0
                    )

                    if isinstance(claude_resp, dict):
                        status = claude_resp.get("status")
                        text = claude_resp.get("text", "")
                        error = claude_resp.get("error", "")

                        if status == "error":
                            error_str = str(error).lower()
                            if "429" in error_str or "quota" in error_str:
                                await self._safe_send_message("Claude Opus API quota exhausted. Sleeping for 5 hours.")
                                try:
                                    await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                                except asyncio.TimeoutError:
                                    pass
                                continue
                            else:
                                await self._safe_send_message(f"Claude error: {error}")
                        elif text:
                            await self._safe_send_message(f"Claude Opus update: {text[:200]}...")

                except asyncio.TimeoutError:
                    await self._safe_send_message("Claude Opus API hung. Restarting loop.")
                    continue
                except Exception as e:
                    await self._safe_send_message(f"Unexpected error with Claude: {e}")

                try:
                    # Gemini Flash
                    gemini_resp = await asyncio.wait_for(
                        ask_gemini(prompt, model="gemini-2.0-flash"),
                        timeout=120.0
                    )

                    if isinstance(gemini_resp, dict):
                        status = gemini_resp.get("status")
                        text = gemini_resp.get("text", "")
                        error = gemini_resp.get("error", "")

                        if status == "error":
                            error_str = str(error).lower()
                            if "429" in error_str or "quota" in error_str:
                                await self._safe_send_message("Gemini Flash API quota exhausted. Sleeping for 5 hours.")
                                try:
                                    await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                                except asyncio.TimeoutError:
                                    pass
                                continue
                            else:
                                await self._safe_send_message(f"Gemini error: {error}")
                        elif text:
                            await self._safe_send_message(f"Gemini Flash update: {text[:200]}...")

                except asyncio.TimeoutError:
                    await self._safe_send_message("Gemini Flash API hung. Restarting loop.")
                    continue
                except Exception as e:
                    await self._safe_send_message(f"Unexpected error with Gemini: {e}")

                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=10.0)
                except asyncio.TimeoutError:
                    pass

        except asyncio.CancelledError:
            pass
        finally:
            await self._safe_send_message("Остановлен ParserDaemon.")

    def start(self):
        if self._task is None:
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_loop())

    async def stop(self):
        if self._task is not None:
            self._stop_event.set()
            await self._task
            self._task = None
