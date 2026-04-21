import asyncio
import logging
import httpx
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini
from src.config.settings import TELEGRAM

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, application):
        self.app = application
        self.is_running = False
        self.task = None
        self.gsroffset = 0
        self.chat_id = TELEGRAM["chat_id"]

    async def start(self):
        if not self.is_running:
            self.is_running = True
            self.task = asyncio.create_task(self._loop())
            logger.info("ParserDaemon started")

    async def stop(self):
        if self.is_running:
            self.is_running = False
            if self.task:
                self.task.cancel()
                try:
                    await self.task
                except asyncio.CancelledError:
                    pass
            logger.info("ParserDaemon stopped")

    async def fetch_wikimedia_image(self):
        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "generator": "search",
            "gsrsearch": "filetype:bitmap",
            "gsrnamespace": 6,
            "gsrlimit": 1,
            "gsroffset": self.gsroffset,
            "prop": "imageinfo",
            "iiprop": "url",
            "format": "json"
        }
        try:
            async with httpx.AsyncClient() as client:
                resp = await client.get(url, params=params)
                if resp.status_code == 200:
                    data = resp.json()
                    pages = data.get("query", {}).get("pages", {})
                    if pages:
                        for page_id, page_info in pages.items():
                            image_info = page_info.get("imageinfo", [])
                            if image_info:
                                self.gsroffset += 1
                                return image_info[0].get("url")
        except Exception as e:
            logger.error(f"Error fetching image from Wikimedia: {e}")
        return None

    async def send_chunks(self, text):
        chunk_size = 4000
        for i in range(0, len(text), chunk_size):
            chunk = text[i:i+chunk_size]
            try:
                await self.app.bot.send_message(chat_id=self.chat_id, text=chunk)
            except Exception as e:
                logger.error(f"Error sending message chunk to Telegram: {e}")

    async def _loop(self):
        prompts = [
            "Тебе дано разрешение на запуск скриптов... Выполни парсинг данных. ",
            "Тебе дано разрешение на запуск скриптов... Выполни серфинг по сети. "
        ]

        while self.is_running:
            for prompt in prompts:
                if not self.is_running:
                    break

                # Fetch optional image to supplement
                image_url = await self.fetch_wikimedia_image()
                full_prompt = prompt
                if image_url:
                    full_prompt += f" Описание изображения по ссылке: {image_url}"

                # 1. Claude
                try:
                    claude_resp = await asyncio.wait_for(
                        ask_claude(full_prompt, model="claude-3-opus-20240229"),
                        timeout=300
                    )
                    claude_text = claude_resp.get("text", "") or claude_resp.get("error", "")
                    await self.send_chunks(f"Claude: {claude_text}")

                    if "quota" in claude_text.lower() or "429" in claude_text:
                        logger.warning("Claude quota exhausted, sleeping for 5 hours")
                        await self.send_chunks("Ожидание 5 часов из-за квоты Claude...")
                        await asyncio.sleep(5 * 3600)
                        continue
                except asyncio.TimeoutError:
                    logger.warning("Claude timeout")
                    await self.send_chunks("Claude timeout")
                except Exception as e:
                    logger.error(f"Claude error: {e}")

                if not self.is_running:
                    break

                # 2. Gemini
                try:
                    gemini_resp = await asyncio.wait_for(
                        ask_gemini(full_prompt, model="gemini-2.0-flash"),
                        timeout=300
                    )
                    gemini_text = gemini_resp.get("text", "") or gemini_resp.get("error", "")
                    await self.send_chunks(f"Gemini: {gemini_text}")

                    if "quota" in gemini_text.lower() or "429" in gemini_text:
                        logger.warning("Gemini quota exhausted, sleeping for 5 hours")
                        await self.send_chunks("Ожидание 5 часов из-за квоты Gemini...")
                        await asyncio.sleep(5 * 3600)
                        continue
                except asyncio.TimeoutError:
                    logger.warning("Gemini timeout")
                    await self.send_chunks("Gemini timeout")
                except Exception as e:
                    logger.error(f"Gemini error: {e}")

                await asyncio.sleep(5)
