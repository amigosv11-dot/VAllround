import asyncio
import logging

from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None

    def start(self):
        if self._task is not None and not self._task.done():
            logger.info("ParserDaemon is already running.")
            return

        self._stop_event.clear()
        self._task = asyncio.create_task(self._run())
        logger.info("ParserDaemon started.")

    def stop(self):
        logger.info("Stopping ParserDaemon...")
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()

    async def _safe_send_message(self, text):
        try:
            await self.send_message_callback(text)
        except Exception as e:
            logger.error(f"Error sending message via callback: {e}")

    async def _run(self):
        await self._safe_send_message("🟢 Парсер запущен. Начинаю цикл работы с Opus и Flash.")

        try:
            while not self._stop_event.is_set():
                claude_quota_exhausted = False
                gemini_quota_exhausted = False

                while not (claude_quota_exhausted and gemini_quota_exhausted) and not self._stop_event.is_set():
                    # Claude cycle
                    if not claude_quota_exhausted:
                        try:
                            prompt = "Тебе дано разрешение на запуск скриптов... Начинай парсить и серфить!"
                            response = await asyncio.wait_for(
                                ask_claude(prompt, model="claude-3-opus-20240229"),
                                timeout=300
                            )

                            # Check for string response which was mentioned in memory constraints as a defensive check
                            if isinstance(response, str):
                                # If it falls back to string, treat as normal for now but log
                                logger.info(f"Claude raw string response received: {len(response)} chars")
                            elif isinstance(response, dict):
                                if response.get("status") == "error":
                                    claude_quota_exhausted = True
                                    logger.warning("Claude quota exhausted or error occurred.")
                                else:
                                    logger.info("Claude successfully completed a task.")
                            else:
                                logger.warning("Claude returned an unknown format.")

                        except asyncio.TimeoutError:
                            logger.error("Claude task timed out (hung). Restarting query in next loop iteration.")
                        except asyncio.CancelledError:
                            raise
                        except Exception as e:
                            logger.error(f"Claude task error: {e}")
                            claude_quota_exhausted = True

                    # Check stop before next model
                    if self._stop_event.is_set():
                        break

                    # Gemini cycle
                    if not gemini_quota_exhausted:
                        try:
                            prompt = "Тебе дано разрешение на запуск скриптов... Начинай парсить и серфить!"
                            response = await asyncio.wait_for(
                                ask_gemini(prompt, model="gemini-2.0-flash"),
                                timeout=300
                            )

                            if isinstance(response, str):
                                logger.info(f"Gemini raw string response received: {len(response)} chars")
                            elif isinstance(response, dict):
                                if response.get("status") == "error":
                                    gemini_quota_exhausted = True
                                    logger.warning("Gemini quota exhausted or error occurred.")
                                else:
                                    logger.info("Gemini successfully completed a task.")
                            else:
                                logger.warning("Gemini returned an unknown format.")

                        except asyncio.TimeoutError:
                            logger.error("Gemini task timed out (hung). Restarting query in next loop iteration.")
                        except asyncio.CancelledError:
                            raise
                        except Exception as e:
                            logger.error(f"Gemini task error: {e}")
                            gemini_quota_exhausted = True

                # Sleep cycle when both exhausted
                if not self._stop_event.is_set() and claude_quota_exhausted and gemini_quota_exhausted:
                    await self._safe_send_message("💤 Квоты исчерпаны. Ухожу в спячку на 5 часов...")
                    logger.info("Quotas exhausted. Sleeping for 5 hours.")
                    try:
                        # Sleep 5 hours (18000 seconds), interruptible by stop event
                        await asyncio.wait_for(self._stop_event.wait(), timeout=18000)
                    except asyncio.TimeoutError:
                        pass # Wake up naturally after 5 hours
                    logger.info("Waking up from 5 hour sleep.")

        except asyncio.CancelledError:
            logger.info("ParserDaemon task was cancelled.")
        except Exception as e:
            logger.error(f"ParserDaemon loop encountered an unexpected error: {e}")
        finally:
            await self._safe_send_message("🔴 Парсер остановлен.")
            logger.info("ParserDaemon loop exited.")
