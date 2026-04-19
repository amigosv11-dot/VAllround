import asyncio
import logging
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini
from src.config.settings import TELEGRAM
from telegram import Bot

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, application=None):
        self.application = application
        self.is_running = False
        self.task = None

    async def start(self):
        if self.is_running:
            return
        self.is_running = True
        self.task = asyncio.create_task(self._daemon_loop())

    async def stop(self):
        self.is_running = False
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
            self.task = None

    async def _send_chunked_message(self, bot, chat_id, text):
        chunk_size = 4000
        for i in range(0, len(text), chunk_size):
            chunk = text[i:i+chunk_size]
            try:
                await bot.send_message(chat_id=chat_id, text=chunk)
            except Exception as e:
                logger.error(f"[ParserDaemon] Error sending message: {e}")

    async def _run_claude_task(self, bot, chat_id):
        prompt = "Тебе дано разрешение на запуск скриптов. Выполни парсинг."
        model = "claude-3-opus-20240229"

        while self.is_running:
            try:
                result = await asyncio.wait_for(
                    ask_claude(question=prompt, model=model),
                    timeout=300
                )
            except asyncio.TimeoutError:
                await self._send_chunked_message(bot, chat_id, "[Claude] Timeout 300s. Перезапуск...")
                continue
            except Exception as e:
                logger.error(f"[Claude Task] Error: {e}")
                await asyncio.sleep(5)
                continue

            status = result.get("status", "")
            error = result.get("error", "")
            text = result.get("text", "")

            if status == "error":
                error_str = str(error).lower()
                if "quota" in error_str or "429" in error_str:
                    await self._send_chunked_message(bot, chat_id, "[Claude] Квота исчерпана.")
                    break
                else:
                    await self._send_chunked_message(bot, chat_id, f"[Claude] Ошибка: {error}")
            else:
                msg = f"[Claude] Результат: {text}"
                await self._send_chunked_message(bot, chat_id, msg)

    async def _run_gemini_task(self, bot, chat_id):
        prompt = "Тебе дано разрешение на запуск скриптов. Выполни серфинг."
        model = "gemini-2.0-flash"

        while self.is_running:
            try:
                result = await asyncio.wait_for(
                    ask_gemini(question=prompt, model=model),
                    timeout=300
                )
            except asyncio.TimeoutError:
                await self._send_chunked_message(bot, chat_id, "[Gemini] Timeout 300s. Перезапуск...")
                continue
            except Exception as e:
                logger.error(f"[Gemini Task] Error: {e}")
                await asyncio.sleep(5)
                continue

            status = result.get("status", "")
            error = result.get("error", "")
            text = result.get("text", "")

            if status == "error":
                error_str = str(error).lower()
                if "quota" in error_str or "429" in error_str:
                    await self._send_chunked_message(bot, chat_id, "[Gemini] Квота исчерпана.")
                    break
                else:
                    await self._send_chunked_message(bot, chat_id, f"[Gemini] Ошибка: {error}")
            else:
                msg = f"[Gemini] Результат: {text}"
                await self._send_chunked_message(bot, chat_id, msg)

    async def _daemon_loop(self):
        bot = self.application.bot if self.application else Bot(token=TELEGRAM["important_token"])
        chat_id = TELEGRAM["chat_id"]

        while self.is_running:
            await self._send_chunked_message(bot, chat_id, "Запускаю цикл парсинга/серфинга...")

            # Run tasks concurrently
            claude_task = asyncio.create_task(self._run_claude_task(bot, chat_id))
            gemini_task = asyncio.create_task(self._run_gemini_task(bot, chat_id))

            await asyncio.gather(claude_task, gemini_task, return_exceptions=True)

            if not self.is_running:
                break

            await self._send_chunked_message(bot, chat_id, "Цикл завершён (квоты исчерпаны). Ожидание 5 часов...")

            try:
                await asyncio.sleep(5 * 3600)
            except asyncio.CancelledError:
                break
