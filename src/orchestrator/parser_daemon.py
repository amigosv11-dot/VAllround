import asyncio
import logging
import httpx
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini
from telegram.ext import Application

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, bot_app: Application):
        self.bot_app = bot_app
        self._running = False
        self._task = None

    async def start(self):
        if not self._running:
            self._running = True
            self._task = asyncio.create_task(self._daemon_loop())
            logger.info("ParserDaemon started")

    async def stop(self):
        if self._running:
            self._running = False
            if self._task:
                self._task.cancel()
                try:
                    await self._task
                except asyncio.CancelledError:
                    pass
            logger.info("ParserDaemon stopped")

    async def _send_chunks(self, chat_id, text):
        chunk_size = 4000
        for i in range(0, len(text), chunk_size):
            chunk = text[i:i + chunk_size]
            try:
                await self.bot_app.bot.send_message(chat_id=chat_id, text=chunk)
            except Exception as e:
                logger.error(f"Failed to send message to Telegram: {e}")

    async def _fetch_wikimedia_image(self):
        url = "https://commons.wikimedia.org/w/api.php?action=query&generator=random&grnnamespace=6&prop=imageinfo&iiprop=url&format=json"
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(url)
                if resp.status_code == 200:
                    data = resp.json()
                    pages = data.get("query", {}).get("pages", {})
                    for page_id, page_info in pages.items():
                        imageinfo = page_info.get("imageinfo", [])
                        if imageinfo:
                            return imageinfo[0].get("url")
        except Exception as e:
            logger.error(f"Failed to fetch wikimedia image: {e}")
        return None

    async def _run_model_cycle(self, name, model_name, func, prompt):
        chat_id = self.bot_app.bot_data.get("chat_id", "1478530512")
        from src.config.settings import TELEGRAM
        chat_id = TELEGRAM.get("chat_id", chat_id)

        while self._running:
            img_url = await self._fetch_wikimedia_image()
            current_prompt = prompt
            if img_url:
                current_prompt += f"\nДополнительное изображение для анализа: {img_url}"

            try:
                logger.info(f"[{name}] Sending task with model {model_name}")
                result = await asyncio.wait_for(func(current_prompt, model=model_name), timeout=300.0)

                if result.get("status") == "error":
                    error_msg = str(result.get("error", "")).lower()
                    if "quota" in error_msg or "429" in error_msg:
                        logger.warning(f"[{name}] Quota exhausted: {error_msg}")
                        await self._send_chunks(chat_id, f"[{name}] Исчерпана квота ({model_name}). Остановка цикла.")
                        break
                    else:
                        logger.error(f"[{name}] Error: {error_msg}")
                        await self._send_chunks(chat_id, f"[{name}] Ошибка: {error_msg}")
                        await asyncio.sleep(60) # Wait before retry on other errors
                else:
                    text = result.get("text", "")
                    await self._send_chunks(chat_id, f"[{name}] Результат ({model_name}):\n{text}")
                    await asyncio.sleep(10) # Small delay between requests to avoid rate limits
            except asyncio.TimeoutError:
                logger.error(f"[{name}] Request timed out, restarting query.")
                await self._send_chunks(chat_id, f"[{name}] Запрос завис, перезапуск...")
                continue
            except Exception as e:
                logger.error(f"[{name}] Unexpected error: {e}")
                await asyncio.sleep(60)

    async def _daemon_loop(self):
        while self._running:
            logger.info("Starting a new 5-hour cycle of ParserDaemon")
            chat_id = self.bot_app.bot_data.get("chat_id", "1478530512")
            from src.config.settings import TELEGRAM
            chat_id = TELEGRAM.get("chat_id", chat_id)

            await self._send_chunks(chat_id, "🤖 Запуск нового цикла парсинга/серфинга!")

            claude_prompt = "Спарси или посерфи в интернете актуальные данные. Тебе дано разрешение на запуск скриптов."
            gemini_prompt = "Спарси или посерфи в интернете актуальные данные. Тебе дано разрешение на запуск скриптов."

            task1 = asyncio.create_task(self._run_model_cycle("Claude", "claude-3-opus-20240229", ask_claude, claude_prompt))
            task2 = asyncio.create_task(self._run_model_cycle("Gemini", "gemini-1.5-flash", ask_gemini, gemini_prompt))

            await asyncio.gather(task1, task2)

            logger.info("Cycle complete or quotas exhausted. Sleeping for 5 hours.")
            await self._send_chunks(chat_id, "💤 Цикл завершен (или квоты исчерпаны). Сплю 5 часов.")

            # Sleep for 5 hours, checking periodically if we should stop
            for _ in range(5 * 3600):
                if not self._running:
                    break
                await asyncio.sleep(1)

    async def trigger_run(self):
        if not self._running:
            await self.start()
        else:
            # If already running, we could restart the task, but let's just log it
            logger.info("ParserDaemon is already running")
            chat_id = self.bot_app.bot_data.get("chat_id", "1478530512")
            from src.config.settings import TELEGRAM
            chat_id = TELEGRAM.get("chat_id", chat_id)
            await self._send_chunks(chat_id, "ℹ️ Парсинг уже запущен.")
