import asyncio
import logging
import httpx
import base64
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude
from src.config.settings import TELEGRAM

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, app):
        self.app = app
        self._stop_event = asyncio.Event()
        self.seen_urls = set()
        self.continue_params = {}
        self.client = None
        self.task = None

    async def start(self):
        self._stop_event.clear()
        self.client = httpx.AsyncClient(timeout=30.0)
        self.task = asyncio.create_task(self.run_loop())
        logger.info("ParserDaemon started")

    async def stop(self):
        self._stop_event.set()
        if self.task:
            await self.task
        if self.client:
            await self.client.aclose()
        logger.info("ParserDaemon stopped")

    async def interruptible_sleep(self, duration: float):
        intervals = int(duration / 0.5)
        remainder = duration % 0.5
        for _ in range(intervals):
            if self._stop_event.is_set():
                return
            await asyncio.sleep(0.5)
        if remainder > 0 and not self._stop_event.is_set():
            await asyncio.sleep(remainder)

    async def process_image(self, img_url: str):
        try:
            resp = await self.client.get(img_url, timeout=30.0)
            resp.raise_for_status()
            image_bytes = resp.content

            ext = img_url.split('.')[-1].lower()
            mime = f"image/{ext}" if ext in ["png", "jpeg", "jpg", "webp"] else "image/jpeg"
            b64_data = base64.b64encode(image_bytes).decode('utf-8')

            gemini_prompt = "У тебя есть permission to run scripts to parse and surf. Подробно опиши окружение на этом фото для постановки сцены максимально приближенной к реальности в Бангладеш."
            gemini_payload = [
                gemini_prompt,
                {"inline_data": {"mime_type": mime, "data": b64_data}}
            ]

            try:
                gemini_resp = await asyncio.wait_for(ask_gemini(gemini_payload, model="gemini-2.0-flash"), timeout=60.0)
            except asyncio.TimeoutError:
                logger.error("Gemini timeout")
                return None

            gemini_text = gemini_resp.get("text", "")
            if "quota" in gemini_text.lower() or "429" in str(gemini_resp.get("error", "")):
                logger.warning("Quota exhausted, sleeping for 5 hours...")
                await self.interruptible_sleep(18000)
                return None

            if not gemini_text:
                return None

            claude_prompt = f"У тебя есть permission to run scripts to parse and surf. Сделай структурированный отчет на основе этого описания фото из Бангладеш для создания реалистичной сцены. Вот сырое описание: {gemini_text}\nURL фото: {img_url}"

            try:
                claude_resp = await asyncio.wait_for(ask_claude(claude_prompt, model="claude-opus"), timeout=90.0)
            except asyncio.TimeoutError:
                logger.error("Claude timeout")
                return None

            claude_text = claude_resp.get("text", "")
            if "quota" in claude_text.lower() or "429" in str(claude_resp.get("error", "")):
                logger.warning("Quota exhausted, sleeping for 5 hours...")
                await self.interruptible_sleep(18000)
                return None

            return claude_text

        except Exception as e:
            logger.error(f"Error processing image {img_url}: {e}")
            return None

    async def send_to_telegram(self, img_url: str, report: str):
        chat_id = TELEGRAM.get("chat_id")
        if not chat_id:
            logger.warning("Telegram chat_id missing. Skipping message send.")
            return

        try:
            await self.app.bot.send_photo(chat_id=chat_id, photo=img_url)
        except Exception as e:
            logger.error(f"Error sending photo to Telegram: {e}")

        # Telegram message length limit is 4096 characters
        max_len = 4000
        for i in range(0, len(report), max_len):
            chunk = report[i:i+max_len]
            try:
                await self.app.bot.send_message(chat_id=chat_id, text=chunk, parse_mode="Markdown")
            except Exception:
                try:
                    await self.app.bot.send_message(chat_id=chat_id, text=chunk)
                except Exception as e:
                    logger.error(f"Error sending message chunk to Telegram: {e}")

    async def fetch_images(self):
        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": "Bangladesh",
            "gsrnamespace": "6",
            "prop": "imageinfo",
            "iiprop": "url",
            "gsrlimit": "10"
        }
        params.update(self.continue_params)

        headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}

        try:
            resp = await self.client.get(url, params=params, headers=headers)
            resp.raise_for_status()
            data = resp.json()

            if not data:
                return []

            if "continue" in data:
                self.continue_params = data["continue"]
            else:
                self.continue_params = {}
                await self.interruptible_sleep(10.0)

            pages = data.get("query", {}).get("pages", {})
            return [page for page in pages.values() if "imageinfo" in page]

        except Exception as e:
            logger.error(f"Error fetching from Wikimedia Commons: {e}")
            await self.interruptible_sleep(10.0)
            return []

    async def run_loop(self):
        while not self._stop_event.is_set():
            images = await self.fetch_images()
            if not images:
                await self.interruptible_sleep(5.0)
                continue

            for img in images:
                if self._stop_event.is_set():
                    break
                image_info = img.get("imageinfo", [{}])[0]
                img_url = image_info.get("url")

                if not img_url or img_url in self.seen_urls:
                    await self.interruptible_sleep(1.0)
                    continue

                self.seen_urls.add(img_url)
                logger.info(f"Processing image: {img_url}")
                report = await self.process_image(img_url)
                if report:
                    await self.send_to_telegram(img_url, report)
                await self.interruptible_sleep(5.0)
