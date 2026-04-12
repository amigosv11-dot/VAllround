import asyncio
import logging
import httpx
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini
from src.config.settings import TELEGRAM

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, bot):
        self.bot = bot
        self.running = False
        self._task = None

    async def start(self):
        if self.running:
            return
        self.running = True
        self._task = asyncio.create_task(self._run_loop())
        logger.info("ParserDaemon started")

    async def stop(self):
        if not self.running:
            return
        self.running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info("ParserDaemon stopped")

    async def fetch_wikimedia_images(self, query: str, limit: int = 5) -> list:
        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "generator": "search",
            "gsrsearch": f"{query} filetype:bitmap",
            "gsrlimit": limit,
            "prop": "imageinfo",
            "iiprop": "url",
            "format": "json"
        }
        images = []
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.get(url, params=params)
                data = resp.json()
                pages = data.get("query", {}).get("pages", {})
                for page_id, page_data in pages.items():
                    imageinfo = page_data.get("imageinfo", [])
                    if imageinfo:
                        images.append(imageinfo[0].get("url"))
        except Exception as e:
            logger.error(f"Error fetching images from Wikimedia Commons: {e}")
        return images

    async def _run_loop(self):
        prompt = (
            "Подробно опиши окружение для постановки сцены максимально приближенной к реальности "
            "в Бангладеш с разных ракурсов."
        )
        chat_id = TELEGRAM.get("chat_id")
        while self.running:
            logger.info("Starting parser daemon cycle")
            text_result = ""
            try:
                # Query Claude first, with timeout
                async with asyncio.timeout(120.0):
                    response = await ask_claude(prompt, "claude-opus")
                    if response.get("status") == "ok":
                        text_result = response.get("text", "")
                    else:
                        raise Exception(response.get("error", "Unknown error with Claude"))
            except Exception as e:
                logger.error(f"Error querying Claude, falling back to Gemini: {e}")
                try:
                    # Fallback to Gemini, with timeout
                    async with asyncio.timeout(120.0):
                        response = await ask_gemini(prompt)
                        if response.get("status") == "ok":
                            text_result = response.get("text", "")
                        else:
                            raise Exception(response.get("error", "Unknown error with Gemini"))
                except Exception as gemini_e:
                    logger.error(f"Error querying Gemini: {gemini_e}")
                    text_result = "Не удалось получить описание окружения из-за ошибки моделей."

            # Fetch images
            images = await self.fetch_wikimedia_images("Bangladesh", 5)

            # Combine text and images
            message_parts = [text_result, "\n\nСсылки на изображения (ракурсы):"]
            for img in images:
                message_parts.append(img)

            final_message = "\n".join(message_parts)

            if chat_id and self.bot:
                try:
                    await self.bot.send_message(chat_id=chat_id, text=final_message)
                    logger.info("Sent parser daemon message to Telegram")
                except Exception as e:
                    logger.error(f"Error sending message to Telegram: {e}")

            # Wait for 5 hours
            try:
                await asyncio.sleep(5 * 3600)
            except asyncio.CancelledError:
                break
