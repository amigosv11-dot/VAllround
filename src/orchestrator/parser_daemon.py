import asyncio
import logging
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback=None):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._stop_event.set() # Initially stopped
        self._task = None

    def start(self):
        if not self._stop_event.is_set():
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._run())

    async def stop(self):
        if self._stop_event.is_set():
            return
        self._stop_event.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        await asyncio.sleep(0) # Allow cancellation to propagate

    async def _send_message(self, text: str):
        if self.send_message_callback:
            try:
                # Truncate to 4000 chars as per Telegram limits (handled by callback if not here, but we can do it here just in case, though usually callback does it. Better let callback do the chunking, we just wrap in try-except)
                await self.send_message_callback(text)
            except Exception as e:
                logger.error(f"[ParserDaemon] Ошибка отправки сообщения: {e}")

    async def _run(self):
        prompt = "Тебе дано разрешение на запуск скриптов для парсинга и серфинга. Выполни задачу и верни результат."

        await self._send_message("🟢 Парсер запущен.")
        try:
            while not self._stop_event.is_set():
                try:
                    # Example logic to query Claude
                    try:
                        claude_resp = await asyncio.wait_for(ask_claude(prompt, model="claude-3-opus-20240229"), timeout=300)
                        if isinstance(claude_resp, dict):
                            if claude_resp.get("status") == "error":
                                if "quota" in str(claude_resp.get("error", "")).lower() or "429" in str(claude_resp.get("error", "")):
                                    await self._send_message("⚠️ Квота Claude исчерпана. Спим 5 часов.")
                                    try:
                                        await asyncio.wait_for(self._stop_event.wait(), timeout=18000)
                                    except asyncio.TimeoutError:
                                        pass
                                    continue
                                else:
                                    await self._send_message(f"❌ Ошибка Claude: {claude_resp.get('error')}")
                            else:
                                await self._send_message(f"✅ Claude: {claude_resp.get('text', '')[:100]}...")
                        elif isinstance(claude_resp, str):
                            await self._send_message(f"✅ Claude: {claude_resp[:100]}...")
                    except asyncio.TimeoutError:
                        await self._send_message("⏳ Claude завис (таймаут). Перезапуск...")
                    except asyncio.CancelledError:
                        raise
                    except Exception as e:
                        await self._send_message(f"❌ Непредвиденная ошибка Claude: {e}")

                    if self._stop_event.is_set():
                        break

                    # Example logic to query Gemini
                    try:
                        gemini_resp = await asyncio.wait_for(ask_gemini(prompt, model="gemini-2.0-flash"), timeout=300)
                        if isinstance(gemini_resp, dict):
                            if gemini_resp.get("status") == "error":
                                if "quota" in str(gemini_resp.get("error", "")).lower() or "429" in str(gemini_resp.get("error", "")):
                                    await self._send_message("⚠️ Квота Gemini исчерпана. Спим 5 часов.")
                                    try:
                                        await asyncio.wait_for(self._stop_event.wait(), timeout=18000)
                                    except asyncio.TimeoutError:
                                        pass
                                    continue
                                else:
                                    await self._send_message(f"❌ Ошибка Gemini: {gemini_resp.get('error')}")
                            else:
                                await self._send_message(f"✅ Gemini: {gemini_resp.get('text', '')[:100]}...")
                        elif isinstance(gemini_resp, str):
                            await self._send_message(f"✅ Gemini: {gemini_resp[:100]}...")
                    except asyncio.TimeoutError:
                        await self._send_message("⏳ Gemini завис (таймаут). Перезапуск...")
                    except asyncio.CancelledError:
                        raise
                    except Exception as e:
                        await self._send_message(f"❌ Непредвиденная ошибка Gemini: {e}")

                    if self._stop_event.is_set():
                        break

                    # Sleep a bit between cycles if not stopped
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=60)
                    except asyncio.TimeoutError:
                        pass
                    except asyncio.CancelledError:
                        raise

                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    logger.error(f"Критическая ошибка в цикле ParserDaemon: {e}")
                    await asyncio.sleep(5) # Delay before retry on critical error
        except asyncio.CancelledError:
            # Expected on shutdown
            pass
        finally:
            await self._send_message("🔴 Парсер остановлен.")
