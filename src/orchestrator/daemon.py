import asyncio
import logging
import httpx
import base64
import mimetypes
from typing import Callable
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, bot, chat_id: int):
        self.bot = bot
        self.chat_id = chat_id
        self.stop_event = asyncio.Event()
        self.task = None
        self.client = None
        self.seen_urls = set()
        self.continue_params = {}

    async def start(self):
        self.stop_event.clear()
        if getattr(self, 'client', None) and self.client.is_closed:
             self.client = None
        if not self.client:
             self.client = httpx.AsyncClient(timeout=30.0)
        self.task = asyncio.create_task(self._run_loop())
        logger.info("ParserDaemon started.")

    async def stop(self):
        self.stop_event.set()
        if self.task:
            await self.task
        if self.client and not self.client.is_closed:
            await self.client.aclose()
        logger.info("ParserDaemon stopped.")

    async def _sleep(self, duration: float):
        intervals = int(duration / 0.5)
        remainder = duration % 0.5
        for _ in range(intervals):
            if self.stop_event.is_set():
                return
            await asyncio.sleep(0.5)
        if remainder and not self.stop_event.is_set():
            await asyncio.sleep(remainder)

    async def _run_loop(self):
        url = "https://commons.wikimedia.org/w/api.php"
        headers = {'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'}
        try:
            while not self.stop_event.is_set():
                params = {
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrsearch": "Bangladesh",
                    "gsrnamespace": "6",
                    "prop": "imageinfo",
                    "iiprop": "url",
                    "gsrlimit": "5"
                }
                params.update(self.continue_params)

                try:
                    resp = await self.client.get(url, params=params, headers=headers, timeout=30.0)
                    resp.raise_for_status()
                    data = resp.json()
                except Exception as e:
                    logger.error(f"Error fetching from Wikimedia: {e}")
                    await self._sleep(60.0)
                    continue

                if not data:
                    logger.error("Empty data from Wikimedia")
                    await self._sleep(60.0)
                    continue

                continue_info = data.get("continue")
                if continue_info:
                    self.continue_params = continue_info
                else:
                    self.continue_params = {}
                    logger.info("Pagination ended. Sleeping and restarting.")
                    await self._sleep(3600.0)
                    continue

                query = data.get("query", {})
                pages = query.get("pages", {})

                for page_id, page_data in pages.items():
                    if self.stop_event.is_set():
                         break
                    imageinfo = page_data.get("imageinfo", [{}])[0]
                    img_url = imageinfo.get("url")

                    if not img_url or img_url in self.seen_urls:
                        continue

                    self.seen_urls.add(img_url)

                    try:
                        img_resp = await self.client.get(img_url, headers=headers, timeout=30.0)
                        img_resp.raise_for_status()
                        img_bytes = img_resp.content
                        mime_type, _ = mimetypes.guess_type(img_url)
                        if not mime_type:
                             mime_type = "image/jpeg"
                        b64_data = base64.b64encode(img_bytes).decode("utf-8")

                        # Process image here
                        prompt = "Analyze this image from Bangladesh in detail. Describe the environment, lighting, objects, people, and atmosphere. Provide a detailed description for setting up a realistic 3D scene."
                        try:
                            gemini_res = await asyncio.wait_for(
                                ask_gemini(
                                    question=[prompt, {"inline_data": {"mime_type": mime_type, "data": b64_data}}],
                                    model="gemini-2.0-flash"
                                ),
                                timeout=60.0
                            )
                        except asyncio.TimeoutError:
                            logger.error("Gemini API timed out.")
                            continue

                        if gemini_res.get("status") == "error":
                            err_msg = gemini_res.get("error", "").lower()
                            if "quota" in err_msg or "429" in err_msg:
                                logger.warning("Quota hit, sleeping for 5 hours.")
                                await self._sleep(5 * 3600)
                            else:
                                logger.error(f"Gemini error: {err_msg}")
                            continue

                        raw_desc = gemini_res.get("text", "")
                        if not raw_desc:
                            continue

                        try:
                            claude_res = await asyncio.wait_for(
                                ask_claude(
                                    question=f"Format the following image description into a well-structured report suitable for 3D scene artists:\n\n{raw_desc}",
                                    model="claude-opus"
                                ),
                                timeout=60.0
                            )
                        except asyncio.TimeoutError:
                            logger.error("Claude API timed out.")
                            continue

                        if claude_res.get("status") == "error":
                            logger.error(f"Claude error: {claude_res.get('error')}")
                            continue

                        final_desc = claude_res.get("text", "")
                        if not final_desc:
                            continue

                        if self.chat_id:
                            try:
                                await self.bot.send_photo(chat_id=self.chat_id, photo=img_url)
                                try:
                                    await self.bot.send_message(chat_id=self.chat_id, text=final_desc, parse_mode="Markdown")
                                except Exception as e_md:
                                    logger.warning(f"Markdown parse error, sending as plain text: {e_md}")
                                    await self.bot.send_message(chat_id=self.chat_id, text=final_desc)
                            except Exception as e_send:
                                logger.error(f"Error sending message to Telegram: {e_send}")


                    except Exception as e:
                        logger.error(f"Error downloading image {img_url}: {e}")

                await self._sleep(10.0)
        finally:
            logger.info("ParserDaemon _run_loop exited.")
