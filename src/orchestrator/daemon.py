import asyncio
import logging
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback=None):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None
        self.seen_urls = set()

    async def _send_msg(self, text: str):
        if self.send_message_callback:
            try:
                await self.send_message_callback(text)
            except Exception as e:
                logger.error(f"[DAEMON] Failed to send message: {e}")

    def start(self):
        if self._task is None:
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run())
            logger.info("[DAEMON] ParserDaemon started.")

    async def stop(self):
        if self._task is not None:
            self._stop_event.set()
            await self._task
            self._task = None
            logger.info("[DAEMON] ParserDaemon stopped.")

    async def _run(self):
        try:
            await self._send_msg("🤖 Парсер-демон запущен. Выдано разрешение на запуск скриптов для парсинга и серфинга.")

            while not self._stop_event.is_set():
                try:
                    # Request to Opus
                    prompt = "Проведи парсинг и серфинг новых данных (у тебя есть разрешение на запуск скриптов). Верни краткий отчет."

                    try:
                        opus_res = await asyncio.wait_for(ask_claude(prompt, model="claude-opus"), timeout=30.0)
                    except asyncio.TimeoutError:
                        logger.warning("[DAEMON] Timeout on ask_claude. Restarting cycle.")
                        continue

                    if opus_res.get("status") == "error":
                        err_msg = opus_res.get("error", "")
                        if "429" in err_msg or "quota" in err_msg.lower():
                            await self._send_msg("⚠️ Квота Claude исчерпана. Ухожу в сон на 5 часов.")
                            try:
                                await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                            except asyncio.TimeoutError:
                                pass
                            continue
                        else:
                            await self._send_msg(f"❌ Ошибка Claude: {err_msg}")
                    else:
                        text = opus_res.get("text", "")
                        if text:
                            await self._send_msg(f"📝 Отчет Opus:\n{text}")

                    # Request to Gemini
                    try:
                        gemini_res = await asyncio.wait_for(ask_gemini(prompt, model="gemini-2.0-flash"), timeout=30.0)
                    except asyncio.TimeoutError:
                        logger.warning("[DAEMON] Timeout on ask_gemini. Restarting cycle.")
                        continue

                    if gemini_res.get("status") == "error":
                        err_msg = gemini_res.get("error", "")
                        if "429" in err_msg or "quota" in err_msg.lower():
                            await self._send_msg("⚠️ Квота Gemini исчерпана. Ухожу в сон на 5 часов.")
                            try:
                                await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                            except asyncio.TimeoutError:
                                pass
                            continue
                        else:
                            await self._send_msg(f"❌ Ошибка Gemini: {err_msg}")
                    else:
                        text = gemini_res.get("text", "")
                        if text:
                            await self._send_msg(f"📝 Отчет Gemini:\n{text}")

                    # Sleep before next cycle, interruptible by stop event
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=60.0)
                    except asyncio.TimeoutError:
                        pass

                except Exception as loop_e:
                    logger.error(f"[DAEMON] Loop error: {loop_e}")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=10.0)
                    except asyncio.TimeoutError:
                        pass
        finally:
            await self._send_msg("🛑 Парсер-демон остановлен.")
