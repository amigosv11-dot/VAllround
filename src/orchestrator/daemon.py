import asyncio
import logging
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini
from src.config.settings import TELEGRAM

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None

    async def _send_msg(self, text):
        try:
            await self.send_message_callback(chat_id=TELEGRAM["chat_id"], text=text)
        except Exception as e:
            logger.error(f"Failed to send message: {e}")

    async def start(self):
        if self._task and not self._task.done():
            await self._send_msg("Daemon is already running.")
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._run_loop())
        await self._send_msg("Daemon started.")

    async def stop(self):
        self._stop_event.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        await self._send_msg("Daemon stopped.")

    async def _run_loop(self):
        try:
            while not self._stop_event.is_set():
                await self._send_msg("Starting parsing cycle...")
                quota_exhausted = False

                # Parsing/Surfing Prompts
                claude_prompt = "Тебе дано разрешение на запуск скриптов. Сделай парсинг/серфинг в интернете."
                gemini_prompt = "Тебе дано разрешение на запуск скриптов. Сделай парсинг/серфинг."

                while not self._stop_event.is_set() and not quota_exhausted:
                    # Query Claude
                    try:
                        resp_claude = await asyncio.wait_for(
                            ask_claude(claude_prompt, model="claude-3-opus-20240229"),
                            timeout=300
                        )
                        if isinstance(resp_claude, dict):
                            if resp_claude.get("status") == "error":
                                err = resp_claude.get("error", "")
                                if "429" in err or "quota" in err.lower():
                                    quota_exhausted = True
                                    await self._send_msg("Claude quota exhausted.")
                    except asyncio.TimeoutError:
                        pass
                    except Exception as e:
                        logger.error(f"Claude loop error: {e}")

                    # Query Gemini
                    try:
                        resp_gemini = await asyncio.wait_for(
                            ask_gemini(gemini_prompt, model="gemini-2.0-flash"),
                            timeout=300
                        )
                        if isinstance(resp_gemini, dict):
                            if resp_gemini.get("status") == "error":
                                err = resp_gemini.get("error", "")
                                if "429" in err or "quota" in err.lower():
                                    quota_exhausted = True
                                    await self._send_msg("Gemini quota exhausted.")
                    except asyncio.TimeoutError:
                        pass
                    except Exception as e:
                        logger.error(f"Gemini loop error: {e}")

                    await asyncio.sleep(1) # Small delay between requests to not overwhelm

                if self._stop_event.is_set():
                    break

                if quota_exhausted:
                    await self._send_msg("Quotas exhausted. Sleeping for 5 hours.")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                    except asyncio.TimeoutError:
                        pass
        except asyncio.CancelledError:
            pass
        finally:
            await self._send_msg("Daemon shutdown complete.")
