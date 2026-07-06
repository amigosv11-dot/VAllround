import asyncio
import logging
import httpx
import base64
from telegram.ext import Application
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude
from src.config.settings import TELEGRAM

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, application: Application = None):
        self.application = application
        self.running = False
        self.seen_urls = set()
        self.stop_event = asyncio.Event()
        self.client = None
        self.task = None

    async def _interruptible_sleep(self, duration: float):
        intervals = int(duration / 0.5)
        for _ in range(intervals):
            if self.stop_event.is_set():
                break
            await asyncio.sleep(0.5)

    async def start(self):
        if self.running:
            return
        self.running = True
        self.stop_event.clear()
        self.client = httpx.AsyncClient(timeout=30.0)
        self.task = asyncio.create_task(self.run_loop())
        logger.info("ParserDaemon started")

    async def stop(self):
        if not self.running:
            return
        self.running = False
        self.stop_event.set()
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        if self.client:
            await self.client.aclose()
        logger.info("ParserDaemon stopped")

    async def run_loop(self):
        headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}
        continue_params = {}

        while self.running and not self.stop_event.is_set():
            try:
                params = {
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrsearch": "Bangladesh",
                    "gsrnamespace": "6",
                    "gsrlimit": "10",
                    "prop": "imageinfo",
                    "iiprop": "url|mime",
                }
                params.update(continue_params)

                resp = await self.client.get("https://commons.wikimedia.org/w/api.php", params=params, headers=headers, timeout=30.0)
                if resp.status_code != 200:
                    logger.error(f"Wiki Commons API error: {resp.status_code}")
                    await self._interruptible_sleep(60)
                    continue

                data = resp.json()
                if not data:
                    logger.warning("Empty data returned from Wiki Commons API")
                    await self._interruptible_sleep(60)
                    continue

                pages = data.get("query", {}).get("pages", {})

                for page_id, page_info in pages.items():
                    imageinfo = page_info.get("imageinfo", [])
                    if not imageinfo:
                        continue

                    img_info = imageinfo[0]
                    img_url = img_info.get("url")
                    mime = img_info.get("mime", "")

                    if not img_url or not mime.startswith("image/"):
                        continue

                    if img_url in self.seen_urls:
                        continue

                    self.seen_urls.add(img_url)

                    # Download image
                    img_resp = await self.client.get(img_url, headers=headers, timeout=30.0)
                    if img_resp.status_code == 200:
                        image_bytes = img_resp.content
                        await self.process_image(img_url, image_bytes, mime)
                        await self._interruptible_sleep(10) # Avoid flooding AI APIs

                if "continue" in data:
                    continue_params = data["continue"]
                else:
                    logger.info("Pagination ended. Resetting search.")
                    continue_params = {}
                    await self._interruptible_sleep(300) # Wait before restarting search

            except Exception as e:
                logger.error(f"Error in ParserDaemon loop: {e}")
                await self._interruptible_sleep(60)

    async def process_image(self, img_url: str, image_bytes: bytes, mime_type: str):
        try:
            b64_data = base64.b64encode(image_bytes).decode("utf-8")

            gemini_prompt = (
                "Ты имеешь разрешение на запуск скриптов для парсинга и серфинга. "
                "Опиши подробно, что изображено на этом фото из Бангладеш."
            )
            gemini_payload = [
                gemini_prompt,
                {"inline_data": {"mime_type": mime_type, "data": b64_data}}
            ]

            gemini_result = await asyncio.wait_for(ask_gemini(gemini_payload, model="gemini-2.0-flash"), timeout=60.0)
            if gemini_result.get("status") != "ok":
                if "quota" in str(gemini_result.get("error", "")).lower() or "429" in str(gemini_result.get("error", "")):
                    logger.warning("Gemini Quota exceeded, sleeping for 5 hours")
                    await self._interruptible_sleep(5 * 3600)
                return

            raw_description = gemini_result.get("text", "")
            if not raw_description:
                return

            claude_prompt = (
                f"Ты имеешь разрешение на запуск скриптов для парсинга и серфинга. "
                f"Вот сырое описание фото из Бангладеш от Gemini:\n\n{raw_description}\n\n"
                f"Составь подробное, хорошо структурированное описание окружения для постановки сцены, "
                f"максимально приближенной к реальности."
            )

            claude_result = await asyncio.wait_for(ask_claude(claude_prompt, model="claude-opus"), timeout=90.0)
            if claude_result.get("status") != "ok":
                if "quota" in str(claude_result.get("error", "")).lower() or "429" in str(claude_result.get("error", "")):
                    logger.warning("Claude Quota exceeded, sleeping for 5 hours")
                    await self._interruptible_sleep(5 * 3600)
                return

            final_report = claude_result.get("text", "")
            if not final_report:
                return

            await self.send_to_telegram(img_url, final_report)

        except asyncio.TimeoutError:
            logger.error("AI processing timed out")
        except Exception as e:
            logger.error(f"Error in process_image: {e}")

    async def send_to_telegram(self, img_url: str, report: str):
        if not self.application:
            return

        chat_id = TELEGRAM.get("chat_id")
        if not chat_id:
            return

        try:
            await self.application.bot.send_photo(chat_id=chat_id, photo=img_url)

            chunk_size = 4000
            for i in range(0, len(report), chunk_size):
                chunk = report[i:i+chunk_size]
                try:
                    await self.application.bot.send_message(
                        chat_id=chat_id,
                        text=chunk,
                        parse_mode="Markdown"
                    )
                except Exception as markdown_err:
                    logger.warning(f"Markdown parsing failed, sending as text: {markdown_err}")
                    await self.application.bot.send_message(
                        chat_id=chat_id,
                        text=chunk
                    )
        except Exception as e:
            logger.error(f"Failed to send to Telegram: {e}")
