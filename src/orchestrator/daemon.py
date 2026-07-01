import asyncio
import logging
import httpx
import base64
from urllib.parse import quote
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude
from src.config.settings import TELEGRAM
import telegram

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, bot):
        self.bot = bot
        self._stop_event = asyncio.Event()
        self._task = None
        self.client = None
        self.seen_urls = set()
        self.chat_id = TELEGRAM.get("chat_id")

    async def start(self):
        if self._task is not None:
            return
        self._stop_event.clear()
        self.client = httpx.AsyncClient(timeout=30.0, headers={'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'})
        self._task = asyncio.create_task(self.run())
        logger.info("[DAEMON] ParserDaemon started.")

    async def stop(self):
        if self._task is None:
            return
        self._stop_event.set()
        await self._task
        self._task = None
        if self.client:
            await self.client.aclose()
            self.client = None
        logger.info("[DAEMON] ParserDaemon stopped.")

    async def _interruptible_sleep(self, delay: float):
        intervals = int(delay / 0.5)
        remainder = delay % 0.5
        for _ in range(intervals):
            if self._stop_event.is_set():
                return False
            await asyncio.sleep(0.5)
        if remainder > 0 and not self._stop_event.is_set():
            await asyncio.sleep(remainder)
        return not self._stop_event.is_set()

    async def _fetch_wikimedia_images(self, continue_params=None):
        if continue_params is None:
            continue_params = {}

        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": "filetype:bitmap",
            "gsrnamespace": "6",
            "gsrlimit": "1",
            "prop": "imageinfo",
            "iiprop": "url|mime"
        }
        params.update(continue_params)

        try:
            resp = await self.client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()
            if not data:
                return None, {}
            return data, data.get("continue", {})
        except Exception as e:
            logger.error(f"[DAEMON] Error fetching Wikimedia images: {e}")
            return None, {}

    def _get_mime_type(self, url: str) -> str:
        ext = url.split('.')[-1].lower()
        if ext in ['jpg', 'jpeg']:
            return 'image/jpeg'
        elif ext == 'png':
            return 'image/png'
        elif ext == 'webp':
            return 'image/webp'
        else:
            return 'image/jpeg'

    async def process_image(self, image_url: str):
        try:
            # Download image
            resp = await self.client.get(image_url)
            resp.raise_for_status()
            image_bytes = resp.content

            # Base64 encode to UTF-8
            b64_data = base64.b64encode(image_bytes).decode('utf-8')
            mime_type = self._get_mime_type(image_url)

            gemini_prompt = "Опиши, что изображено на этом фото подробно."
            gemini_input = [
                gemini_prompt,
                {"inline_data": {"mime_type": mime_type, "data": b64_data}}
            ]

            logger.info(f"[DAEMON] Asking Gemini for {image_url}")
            gemini_resp = await asyncio.wait_for(
                ask_gemini(gemini_input, model="gemini-2.0-flash"),
                timeout=60.0
            )

            if gemini_resp.get("status") == "error":
                error_msg = str(gemini_resp.get("error", "")).lower()
                if "quota" in error_msg or "429" in error_msg:
                    logger.warning("[DAEMON] Gemini quota exhausted. Sleeping for 5 hours.")
                    await self._interruptible_sleep(5 * 3600)
                    return None
                logger.error(f"[DAEMON] Gemini error: {gemini_resp.get('error')}")
                return None

            gemini_text = gemini_resp.get("text", "")
            if not gemini_text:
                return None

            claude_prompt = f"Ты имеешь разрешение на запуск скриптов для парсинга и серфинга. На основе описания изображения, составь финальный отчет. Описание: {gemini_text}"

            logger.info(f"[DAEMON] Asking Claude for report")
            claude_resp = await asyncio.wait_for(
                ask_claude(claude_prompt, model="claude-opus"),
                timeout=60.0
            )

            if claude_resp.get("status") == "error":
                error_msg = str(claude_resp.get("error", "")).lower()
                if "quota" in error_msg or "429" in error_msg:
                    logger.warning("[DAEMON] Claude quota exhausted. Sleeping for 5 hours.")
                    await self._interruptible_sleep(5 * 3600)
                    return None
                logger.error(f"[DAEMON] Claude error: {claude_resp.get('error')}")
                return None

            claude_text = claude_resp.get("text", "")
            return claude_text

        except asyncio.TimeoutError:
            logger.error(f"[DAEMON] Timeout processing image {image_url}")
            return None
        except Exception as e:
            logger.error(f"[DAEMON] Error processing image {image_url}: {e}")
            return None

    async def _send_to_telegram(self, image_url: str, report: str):
        if not self.chat_id:
            return

        try:
            # Send photo without caption
            await self.bot.send_photo(chat_id=self.chat_id, photo=image_url)

            # Chunk and send description
            chunk_size = 4000
            for i in range(0, len(report), chunk_size):
                chunk = report[i:i+chunk_size]
                try:
                    await self.bot.send_message(
                        chat_id=self.chat_id,
                        text=chunk,
                        parse_mode=telegram.constants.ParseMode.MARKDOWN
                    )
                except telegram.error.BadRequest as e:
                    # Fallback to plain text
                    logger.warning(f"[DAEMON] Markdown error: {e}. Sending as plain text.")
                    await self.bot.send_message(
                        chat_id=self.chat_id,
                        text=chunk
                    )
                await asyncio.sleep(0.5) # rate limit
        except Exception as e:
            logger.error(f"[DAEMON] Error sending to Telegram: {e}")

    async def run(self):
        continue_params = {}
        while not self._stop_event.is_set():
            data, continue_params = await self._fetch_wikimedia_images(continue_params)

            if data and "query" in data and "pages" in data["query"]:
                pages = data["query"]["pages"]
                for page_id, page_info in pages.items():
                    if self._stop_event.is_set():
                        break

                    if "imageinfo" in page_info and len(page_info["imageinfo"]) > 0:
                        image_info = page_info["imageinfo"][0]
                        image_url = image_info.get("url")

                        if image_url:
                            if image_url in self.seen_urls:
                                await self._interruptible_sleep(2.0)
                                continue
                            self.seen_urls.add(image_url)
                            logger.info(f"[DAEMON] Found image: {image_url}")

                            report = await self.process_image(image_url)
                            if report:
                                await self._send_to_telegram(image_url, report)

            if not continue_params:
                logger.info("[DAEMON] Pagination ended. Resetting search.")
                continue_params = {}
                if not await self._interruptible_sleep(60.0):
                    break
            else:
                if not await self._interruptible_sleep(10.0):
                    break

        logger.info("[DAEMON] ParserDaemon run loop finished.")
