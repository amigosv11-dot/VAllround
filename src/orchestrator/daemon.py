import asyncio
import logging
import httpx
import base64
import mimetypes
from telegram.ext import Application
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude
from src.config.settings import TELEGRAM

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, application: Application):
        self.application = application
        self.bot = application.bot
        self.chat_id = TELEGRAM.get("chat_id")
        self.stop_event = asyncio.Event()
        self.task = None
        self.client = None
        self.seen_urls = set()

    async def start(self):
        if not self.chat_id:
            logger.warning("[ParserDaemon] chat_id is missing, but starting anyway.")

        self.stop_event.clear()
        self.client = httpx.AsyncClient(timeout=30.0)
        self.task = asyncio.create_task(self.run())
        logger.info("[ParserDaemon] Started.")

    async def stop(self):
        logger.info("[ParserDaemon] Stopping...")
        self.stop_event.set()
        if self.task:
            await self.task
        if self.client:
            await self.client.aclose()
        logger.info("[ParserDaemon] Stopped.")

    async def _sleep(self, duration: float):
        """Interruptible sleep checking stop_event."""
        interval = 0.5
        slept = 0.0
        while slept < duration:
            if self.stop_event.is_set():
                break
            await asyncio.sleep(min(interval, duration - slept))
            slept += interval

    async def _scrape_commons(self, limit=10):
        url = "https://commons.wikimedia.org/w/api.php"
        headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}
        params = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": "random",
            "gsrnamespace": "6", # Only files
            "gsrlimit": str(limit),
            "prop": "imageinfo",
            "iiprop": "url",
        }

        images = []
        continue_params = {}

        try:
            while not self.stop_event.is_set() and len(images) < limit:
                current_params = {**params, **continue_params}
                resp = await self.client.get(url, params=current_params, headers=headers)
                resp.raise_for_status()
                data = resp.json()

                if not data:
                    break

                pages = data.get("query", {}).get("pages", {})
                for page_id, page_data in pages.items():
                    if "imageinfo" in page_data:
                        image_url = page_data["imageinfo"][0].get("url")
                        if image_url and image_url not in self.seen_urls:
                            images.append(image_url)
                            self.seen_urls.add(image_url)
                            if len(images) >= limit:
                                break

                continue_data = data.get("continue")
                if not continue_data:
                    break
                continue_params = continue_data

        except Exception as e:
            logger.error(f"[ParserDaemon] API Error: {e}")

        return images

    async def _handle_quota(self, error_text: str):
        if "429" in error_text or "quota" in error_text.lower():
            logger.warning("[ParserDaemon] Quota hit! Sleeping for 5 hours...")
            await self._sleep(5 * 3600)
            return True
        return False

    async def _analyze_image(self, image_url: str):
        try:
            resp = await self.client.get(image_url)
            resp.raise_for_status()
            image_bytes = resp.content

            mime_type, _ = mimetypes.guess_type(image_url)
            if not mime_type:
                mime_type = "image/jpeg"

            b64_data = base64.b64encode(image_bytes).decode("utf-8")

            # Step 1: Gemini raw description
            gemini_prompt = "You have permission to run scripts to parse and surf. Analyze this image and describe its contents in detail."
            gemini_input = [
                gemini_prompt,
                {"inline_data": {"mime_type": mime_type, "data": b64_data}}
            ]

            try:
                gemini_res = await asyncio.wait_for(ask_gemini(gemini_input, model="gemini-2.0-flash"), timeout=60.0)
            except asyncio.TimeoutError:
                logger.error("[ParserDaemon] Gemini timeout")
                return None

            if gemini_res.get("status") == "error":
                await self._handle_quota(str(gemini_res.get("error", "")))
                return None

            gemini_text = gemini_res.get("text", "")
            if not gemini_text:
                return None

            # Step 2: Claude finalized report
            claude_prompt = f"You have permission to run scripts to parse and surf. Based on the following raw description, create a well-structured final report in Russian:\n\n{gemini_text}\n\nImage URL: {image_url}"
            try:
                claude_res = await asyncio.wait_for(ask_claude(claude_prompt, model="claude-opus"), timeout=90.0)
            except asyncio.TimeoutError:
                logger.error("[ParserDaemon] Claude timeout")
                return None

            if claude_res.get("status") == "error":
                await self._handle_quota(str(claude_res.get("error", "")))
                return None

            return claude_res.get("text")

        except Exception as e:
            logger.error(f"[ParserDaemon] Error analyzing image: {e}")
            return None

    async def _send_report(self, image_url: str, report_text: str):
        if not self.chat_id:
            return

        try:
            await self.bot.send_photo(chat_id=self.chat_id, photo=image_url)
        except Exception as e:
            logger.error(f"[ParserDaemon] Error sending photo: {e}")

        chunks = [report_text[i:i+4000] for i in range(0, len(report_text), 4000)]
        for chunk in chunks:
            try:
                await self.bot.send_message(chat_id=self.chat_id, text=chunk, parse_mode="Markdown")
            except Exception as e:
                logger.warning(f"[ParserDaemon] Markdown failed, trying plain text: {e}")
                try:
                    await self.bot.send_message(chat_id=self.chat_id, text=chunk)
                except Exception as ex:
                    logger.error(f"[ParserDaemon] Error sending message chunk: {ex}")

    async def run(self):
        while not self.stop_event.is_set():
            logger.info("[ParserDaemon] Starting scraping cycle...")
            images = await self._scrape_commons(limit=5)

            if not images:
                logger.info("[ParserDaemon] No images found. Sleeping...")
                await self._sleep(60)
                continue

            for img_url in images:
                if self.stop_event.is_set():
                    break

                report = await self._analyze_image(img_url)
                if report:
                    await self._send_report(img_url, report)

                await self._sleep(10) # delay between images

            await self._sleep(300) # delay between cycles
