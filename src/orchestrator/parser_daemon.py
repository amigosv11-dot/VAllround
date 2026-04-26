import asyncio
import logging
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback):
        self.send_message = send_message_callback
        self._stop_event = asyncio.Event()
        self._stop_event.set()  # Initial state is stopped
        self._task = None
        self.prompt = (
            "Тебе дано разрешение на запуск скриптов. "
            "Твоя задача - парсить или серфить. "
            "Выполняй свою задачу максимально эффективно."
        )

    def start(self):
        if not self._stop_event.is_set():
            logger.info("Daemon is already running.")
            return False

        logger.info("Starting ParserDaemon...")
        self._stop_event.clear()
        self._task = asyncio.create_task(self._run_loop())
        return True

    def stop(self):
        if self._stop_event.is_set():
            return False

        logger.info("Stopping ParserDaemon...")
        self._stop_event.set()
        if self._task:
            self._task.cancel()
        return True

    async def _send_chunked_message(self, text: str):
        # Chunk text to respect Telegram's 4096 character limit
        chunk_size = 4000
        for i in range(0, len(text), chunk_size):
            chunk = text[i:i + chunk_size]
            try:
                await self.send_message(chunk)
            except Exception as e:
                logger.error(f"Failed to send message chunk: {e}")

    async def _run_loop(self):
        await self._send_chunked_message("🟢 Парсер-демон запущен. Начинаю цикл парсинга/серфинга.")

        while not self._stop_event.is_set():
            try:
                # Ask Claude
                await self._send_chunked_message("Задаю задачу Claude Opus...")
                try:
                    claude_resp = await asyncio.wait_for(
                        ask_claude(self.prompt, model="claude-3-opus-20240229"),
                        timeout=300
                    )

                    if isinstance(claude_resp, str):
                        claude_text = claude_resp
                    else:
                        claude_text = claude_resp.get("text", str(claude_resp))

                    await self._send_chunked_message(f"Claude ответил:\n{claude_text}")
                except asyncio.TimeoutError:
                    await self._send_chunked_message("Claude: Timeout Error (запрос повис)")
                except Exception as e:
                    if "quota" in str(e).lower() or "429" in str(e):
                        await self._send_chunked_message("Claude: Квота исчерпана или ошибка 429. Ждем 5 часов.")
                        await self._wait_5_hours()
                        continue
                    else:
                        await self._send_chunked_message(f"Claude: Ошибка: {e}")

                # Yield control
                await asyncio.sleep(1)

                # Ask Gemini
                await self._send_chunked_message("Задаю задачу Gemini Flash...")
                try:
                    gemini_resp = await asyncio.wait_for(
                        ask_gemini(self.prompt, model="gemini-2.0-flash"),
                        timeout=300
                    )

                    if isinstance(gemini_resp, str):
                        gemini_text = gemini_resp
                    else:
                        gemini_text = gemini_resp.get("text", str(gemini_resp))

                    await self._send_chunked_message(f"Gemini ответил:\n{gemini_text}")
                except asyncio.TimeoutError:
                    await self._send_chunked_message("Gemini: Timeout Error (запрос повис)")
                except Exception as e:
                    if "quota" in str(e).lower() or "429" in str(e):
                        await self._send_chunked_message("Gemini: Квота исчерпана или ошибка 429. Ждем 5 часов.")
                        await self._wait_5_hours()
                        continue
                    else:
                        await self._send_chunked_message(f"Gemini: Ошибка: {e}")

                # Small delay between cycles
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=10)
                except asyncio.TimeoutError:
                    pass

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Unexpected error in _run_loop: {e}")
                await asyncio.sleep(5)

        await self._send_chunked_message("🔴 Парсер-демон остановлен.")

    async def _wait_5_hours(self):
        try:
            # 5 hours = 5 * 3600 = 18000 seconds
            await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
        except asyncio.TimeoutError:
            # Timeout is expected when we successfully wait 5 hours
            pass
