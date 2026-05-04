import asyncio
import logging
from typing import Callable, Awaitable

from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback: Callable[[str], Awaitable[None]]):
        self._stop_event = asyncio.Event()
        self._task = None
        self.send_message_callback = send_message_callback

    async def _safe_send_message(self, message: str):
        try:
            await self.send_message_callback(message)
        except Exception as e:
            logger.error(f"[Daemon] Failed to send message: {e}")

    async def start(self):
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_loop())
            await self._safe_send_message("🟢 Парсинг запущен.")

    async def stop(self):
        if self._task and not self._task.done():
            self._stop_event.set()
            await self._task
            self._task = None
            await self._safe_send_message("🔴 Парсинг остановлен.")

    async def _run_loop(self):
        prompt = (
            "Тебе дано разрешение на запуск скриптов. "
            "Спарси случайные интересные статьи или поисследуй новые темы. "
            "Дай краткую сводку того, что ты нашел."
        )

        while not self._stop_event.is_set():
            try:
                # Ask Claude Opus
                try:
                    logger.info("[Daemon] Запрашиваем Claude...")
                    claude_resp = await asyncio.wait_for(
                        ask_claude(question=prompt, model="claude-3-opus-20240229"),
                        timeout=300
                    )

                    if isinstance(claude_resp, str):
                        claude_resp = {"status": "ok", "text": claude_resp, "error": ""}

                    if claude_resp.get("status") == "error":
                        error_msg = str(claude_resp.get("error", "")).lower()
                        if "quota" in error_msg or "rate limit" in error_msg or "429" in error_msg:
                            logger.warning("[Daemon] Claude quota exceeded. Sleeping for 5 hours.")
                            await self._safe_send_message("⏳ Квота Claude исчерпана. Спим 5 часов...")
                            await self._sleep_interruptible(5 * 3600)
                            continue
                        else:
                            logger.error(f"[Daemon] Claude error: {claude_resp.get('error')}")
                    else:
                        text = claude_resp.get("text", "")
                        logger.info(f"[Daemon] Claude ответил: {len(text)} символов.")
                except asyncio.TimeoutError:
                    logger.error("[Daemon] Claude timeout. Restarting loop...")
                    continue
                except Exception as e:
                    logger.error(f"[Daemon] Error querying Claude: {e}")

                if self._stop_event.is_set():
                    break

                # Ask Gemini Flash
                try:
                    logger.info("[Daemon] Запрашиваем Gemini...")
                    gemini_resp = await asyncio.wait_for(
                        ask_gemini(question=prompt, model="gemini-2.0-flash"),
                        timeout=300
                    )

                    if isinstance(gemini_resp, str):
                        gemini_resp = {"status": "ok", "text": gemini_resp, "error": ""}

                    if gemini_resp.get("status") == "error":
                        error_msg = str(gemini_resp.get("error", "")).lower()
                        if "quota" in error_msg or "rate limit" in error_msg or "429" in error_msg:
                            logger.warning("[Daemon] Gemini quota exceeded. Sleeping for 5 hours.")
                            await self._safe_send_message("⏳ Квота Gemini исчерпана. Спим 5 часов...")
                            await self._sleep_interruptible(5 * 3600)
                            continue
                        else:
                            logger.error(f"[Daemon] Gemini error: {gemini_resp.get('error')}")
                    else:
                        text = gemini_resp.get("text", "")
                        logger.info(f"[Daemon] Gemini ответил: {len(text)} символов.")
                except asyncio.TimeoutError:
                    logger.error("[Daemon] Gemini timeout. Restarting loop...")
                    continue
                except Exception as e:
                    logger.error(f"[Daemon] Error querying Gemini: {e}")

                # Optional sleep between iterations to avoid spamming if both succeed fast
                await self._sleep_interruptible(60)

            except Exception as e:
                logger.error(f"[Daemon] Critical error in daemon loop: {e}")
                await self._sleep_interruptible(60)

    async def _sleep_interruptible(self, duration: float):
        chunk = 1.0
        elapsed = 0.0
        while elapsed < duration and not self._stop_event.is_set():
            await asyncio.sleep(min(chunk, duration - elapsed))
            elapsed += chunk
