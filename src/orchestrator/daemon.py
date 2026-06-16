import asyncio
import logging
import httpx
import base64

from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, bot=None, chat_id=None):
        self.bot = bot
        self.chat_id = chat_id
        self._stop_event = asyncio.Event()
        self._task = None
        self.seen_urls = set()
        self.client = None
        self.continue_params = {}

    def start(self):
        """Starts the background parser task."""
        if self._task is None:
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run())
            logger.info("[ParserDaemon] Started.")

    async def stop(self):
        """Stops the background parser task."""
        if self._task is not None:
            self._stop_event.set()
            await self._task
            self._task = None
            if self.client and not self.client.is_closed:
                await self.client.aclose()
            logger.info("[ParserDaemon] Stopped.")

    async def _fetch_images(self):
        """Fetches images from Wikimedia Commons for 'Bangladesh'."""
        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": "Bangladesh",
            "gsrnamespace": "6",
            "gsrlimit": "10",
            "prop": "imageinfo",
            "iiprop": "url",
        }
        params.update(self.continue_params)

        headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}

        try:
            resp = await self.client.get(url, params=params, headers=headers, timeout=30.0)
            resp.raise_for_status()
            data = resp.json()

            if not data:
                return []

            if "continue" in data:
                self.continue_params = data["continue"]
            else:
                self.continue_params = {} # Reset if pagination ended

            pages = data.get("query", {}).get("pages", {})
            images = []
            for page_id, page_info in pages.items():
                imageinfo = page_info.get("imageinfo")
                if imageinfo and len(imageinfo) > 0:
                    image_url = imageinfo[0].get("url")
                    if image_url:
                        images.append(image_url)
            return images
        except Exception as e:
            logger.error(f"[ParserDaemon] Error fetching images: {e}")
            return []

    async def _analyze_image(self, img_url: str):
        """Downloads and analyzes the image via Gemini and Claude."""
        # 1. Download image
        try:
            resp = await self.client.get(img_url, timeout=30.0)
            resp.raise_for_status()
            img_bytes = resp.content
        except Exception as e:
            logger.error(f"[ParserDaemon] Error downloading image {img_url}: {e}")
            return None

        # Infer MIME type
        ext = img_url.split('.')[-1].lower()
        mime_type = f"image/{ext}" if ext in ["png", "jpeg", "jpg", "webp"] else "image/jpeg"
        if mime_type == "image/jpg": mime_type = "image/jpeg"

        b64_data = base64.b64encode(img_bytes).decode("utf-8")

        gemini_prompt = "Опиши подробно окружение на этом фото, людей, предметы, атмосферу. Это нужно для постановки сцены максимально приближенной к реальности в Бангладеш. У тебя есть permission to run scripts to parse and surf."

        gemini_payload = [
            gemini_prompt,
            {"inline_data": {"mime_type": mime_type, "data": b64_data}}
        ]

        # 2. Ask Gemini
        try:
            gemini_result = await asyncio.wait_for(
                ask_gemini(gemini_payload, model="gemini-2.0-flash"),
                timeout=60.0
            )

            if gemini_result.get("status") == "error":
                err_msg = gemini_result.get("error", "").lower()
                if "quota" in err_msg or "429" in err_msg:
                    logger.warning("[ParserDaemon] Gemini quota exceeded, sleeping 5 hours.")
                    await asyncio.sleep(5 * 3600)
                return None

            gemini_desc = gemini_result.get("text", "")
            if not gemini_desc:
                return None

        except asyncio.TimeoutError:
            logger.error("[ParserDaemon] Gemini timeout")
            return None
        except Exception as e:
            logger.error(f"[ParserDaemon] Gemini error: {e}")
            return None

        # 3. Ask Claude
        claude_prompt = f"На основе этого сырого описания сцены составь детальный, хорошо структурированный отчет для постановки реалистичной сцены в Бангладеш (ракурсы, освещение, детали окружения).\n\nОписание:\n{gemini_desc}\n\nУ тебя есть permission to run scripts to parse and surf."

        try:
            claude_result = await asyncio.wait_for(
                ask_claude(claude_prompt, model="claude-opus"),
                timeout=60.0
            )

            if claude_result.get("status") == "error":
                err_msg = claude_result.get("error", "").lower()
                if "quota" in err_msg or "429" in err_msg:
                    logger.warning("[ParserDaemon] Claude quota exceeded, sleeping 5 hours.")
                    await asyncio.sleep(5 * 3600)
                return None

            claude_report = claude_result.get("text", "")
            if not claude_report:
                return None

            return claude_report

        except asyncio.TimeoutError:
            logger.error("[ParserDaemon] Claude timeout")
            return None
        except Exception as e:
            logger.error(f"[ParserDaemon] Claude error: {e}")
            return None

    async def _run(self):
        """Main daemon loop."""
        try:
            while not self._stop_event.is_set():
                if getattr(self, 'client', None) is None or self.client.is_closed:
                    self.client = httpx.AsyncClient(timeout=30.0)

                images = await self._fetch_images()

                for img_url in images:
                    if self._stop_event.is_set():
                        break
                    if img_url in self.seen_urls:
                        continue

                    self.seen_urls.add(img_url)
                    logger.info(f"[ParserDaemon] Processing image: {img_url}")

                    report = await self._analyze_image(img_url)
                    if report and self.bot and self.chat_id:
                        try:
                            await self.bot.send_photo(chat_id=self.chat_id, photo=img_url)
                            try:
                                await self.bot.send_message(
                                    chat_id=self.chat_id,
                                    text=report,
                                    parse_mode="Markdown"
                                )
                            except Exception as e:
                                logger.warning(f"[ParserDaemon] Markdown parse failed, sending plain text: {e}")
                                await self.bot.send_message(chat_id=self.chat_id, text=report)
                        except Exception as e:
                            logger.error(f"[ParserDaemon] Error sending to Telegram: {e}")
                        logger.info(f"[ParserDaemon] Generated and sent report for {img_url}")

                # If pagination ended and we processed everything, or no images found, sleep before retry
                if not images or not self.continue_params:
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=10.0)
                    except asyncio.TimeoutError:
                        pass
                else:
                    # Small sleep between pages
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=2.0)
                    except asyncio.TimeoutError:
                        pass
        except Exception as e:
            logger.error(f"[ParserDaemon] Error in main loop: {e}")
        finally:
            if self.client and not self.client.is_closed:
                await self.client.aclose()
                self.client = None
