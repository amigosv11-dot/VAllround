import asyncio
import logging
import httpx
import base64
from typing import Optional, Tuple
from telegram import Bot

from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude
from src.config.settings import TELEGRAM

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, bot: Bot = None):
        self.bot = bot
        self._stop_event = asyncio.Event()
        self._task = None
        self.seen_urls = set()
        self.client = None
        self.continue_params = {}

    async def _sleep_interruptible(self, seconds: float):
        """Interruptible sleep to allow graceful shutdown during long waits."""
        intervals = int(seconds / 0.5)
        remainder = seconds % 0.5
        for _ in range(intervals):
            if self._stop_event.is_set():
                return
            await asyncio.sleep(0.5)
        if remainder and not self._stop_event.is_set():
            await asyncio.sleep(remainder)

    async def start(self):
        """Starts the background parsing daemon."""
        if getattr(self, 'client', None) is None or self.client.is_closed:
            self.client = httpx.AsyncClient(timeout=30.0)

        self._stop_event.clear()

        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run_loop())
            logger.info("ParserDaemon started.")

    async def stop(self):
        """Stops the background parsing daemon gracefully."""
        logger.info("Stopping ParserDaemon...")
        self._stop_event.set()
        if self._task and not self._task.done():
            await self._task

        if self.client and not self.client.is_closed:
            await self.client.aclose()

        logger.info("ParserDaemon stopped.")

    async def _fetch_wikimedia_images(self) -> list:
        """Fetches a batch of images from the Wikimedia Commons API."""
        url = "https://commons.wikimedia.org/w/api.php"
        headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}

        params = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": "filetype:bitmap",
            "gsrnamespace": "6", # Strictly files
            "gsrlimit": "5",
            "prop": "imageinfo",
            "iiprop": "url|extmetadata",
        }

        if self.continue_params:
            params.update(self.continue_params)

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

            pages = data.get("query", {}).get("pages", {})
            images = []
            for page_id, page_data in pages.items():
                imageinfo = page_data.get("imageinfo", [])
                if imageinfo:
                    img_url = imageinfo[0].get("url")
                    if img_url:
                        images.append(img_url)
            return images

        except Exception as e:
            logger.error(f"[Daemon] Error fetching from Wikimedia: {e}")
            return []

    async def _download_image_as_base64(self, url: str) -> Tuple[Optional[str], Optional[str]]:
        """Downloads an image and returns its base64 encoding and MIME type."""
        try:
            ext = url.split('.')[-1].lower()
            mime_type = "image/jpeg"
            if ext in ("png", "gif", "webp"):
                mime_type = f"image/{ext}"
            elif ext == "jpg":
                mime_type = "image/jpeg"

            resp = await self.client.get(url)
            resp.raise_for_status()
            b64_data = base64.b64encode(resp.content).decode("utf-8")
            return b64_data, mime_type
        except Exception as e:
            logger.error(f"[Daemon] Error downloading image {url}: {e}")
            return None, None

    async def _send_to_telegram(self, photo_url: str, text: str):
        """Sends the processed report and photo to Telegram."""
        if not self.bot or not TELEGRAM.get("chat_id"):
            return

        chat_id = TELEGRAM["chat_id"]

        try:
            # Send photo without caption due to 1024 char limit
            await self.bot.send_photo(chat_id=chat_id, photo=photo_url)
        except Exception as e:
            logger.error(f"[Daemon] Failed to send photo: {e}")

        try:
            # Send description with Markdown
            await self.bot.send_message(chat_id=chat_id, text=text, parse_mode="Markdown")
        except Exception as e:
            logger.error(f"[Daemon] Markdown send failed, falling back to plain text: {e}")
            try:
                # Fallback to plain text
                await self.bot.send_message(chat_id=chat_id, text=text)
            except Exception as inner_e:
                logger.error(f"[Daemon] Failed to send description entirely: {inner_e}")

    async def _analyze_image(self, b64_data: str, mime_type: str, img_url: str) -> str:
        """Executes a two-step AI analysis using Gemini and Claude."""
        gemini_prompt = "Опиши подробно это изображение. У тебя есть разрешение запускать скрипты для парсинга и серфинга."

        gemini_input = [
            gemini_prompt,
            {"inline_data": {"mime_type": mime_type, "data": b64_data}}
        ]

        try:
            # Step 1: Raw analysis by Gemini Vision
            gemini_res = await asyncio.wait_for(
                ask_gemini(gemini_input, model="gemini-2.0-flash"),
                timeout=60.0
            )

            if gemini_res.get("status") == "error":
                raise Exception(gemini_res.get("error", "Unknown Gemini error"))

            raw_description = gemini_res.get("text", "")
            if not raw_description:
                raise Exception("Empty text returned from Gemini")

            # Step 2: Structured report by Claude
            claude_prompt = (
                f"Создай структурированный отчет об изображении на основе сырого описания: {raw_description}. "
                f"У тебя есть разрешение запускать скрипты для парсинга и серфинга. URL изображения: {img_url}"
            )

            claude_res = await asyncio.wait_for(
                ask_claude(claude_prompt, model="claude-opus"),
                timeout=60.0
            )

            if claude_res.get("status") == "error":
                raise Exception(claude_res.get("error", "Unknown Claude error"))

            final_report = claude_res.get("text", "")
            return final_report

        except TimeoutError:
            raise Exception("AI analysis timed out (TimeoutError)")

    async def _run_loop(self):
        """Main background scraping loop."""
        try:
            while not self._stop_event.is_set():
                try:
                    images = await self._fetch_wikimedia_images()

                    if not images:
                        self.continue_params = {}
                        await self._sleep_interruptible(60.0)
                        continue

                    for img_url in images:
                        if self._stop_event.is_set():
                            break

                        if img_url in self.seen_urls:
                            await self._sleep_interruptible(1.0)
                            continue

                        self.seen_urls.add(img_url)

                        b64_data, mime_type = await self._download_image_as_base64(img_url)
                        if not b64_data:
                            await self._sleep_interruptible(1.0)
                            continue

                        logger.info(f"[Daemon] Analyzing image: {img_url}")
                        final_report = await self._analyze_image(b64_data, mime_type, img_url)

                        if final_report:
                            await self._send_to_telegram(img_url, final_report)

                        await self._sleep_interruptible(15.0)

                except Exception as e:
                    error_msg = str(e).lower()
                    if "quota" in error_msg or "429" in error_msg or "timeouterror" in error_msg:
                        logger.warning(f"Quota exhausted, rate limit hit, or timeout. Sleeping for 5 hours. Error: {e}")
                        await self._sleep_interruptible(18000.0)
                    else:
                        logger.error(f"Unexpected error in loop: {e}")
                        await self._sleep_interruptible(60.0)

        finally:
            logger.info("ParserDaemon loop exited.")
