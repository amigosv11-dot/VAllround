import asyncio
import logging
import httpx
from telegram import Bot
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, bot: Bot, chat_id: int):
        self.bot = bot
        self.chat_id = chat_id
        self._task = None
        self._stop_event = asyncio.Event()
        self.client = None
        self.seen_urls = set()
        self.continue_params = {}

    async def start(self):
        if self._task is None:
            self._stop_event.clear()
            if getattr(self, 'client', None) and self.client.is_closed:
                self.client = httpx.AsyncClient(timeout=30.0)
            elif not getattr(self, 'client', None):
                self.client = httpx.AsyncClient(timeout=30.0)
            self._task = asyncio.create_task(self._loop())
            logger.info("ParserDaemon started")

    async def stop(self):
        if self._task is not None:
            self._stop_event.set()
            await self._task
            self._task = None
            logger.info("ParserDaemon stopped")
        if getattr(self, 'client', None) and not self.client.is_closed:
            await self.client.aclose()

    async def _loop(self):
        while not self._stop_event.is_set():
            try:
                # Fetching Wikimedia Commons API
                url = "https://commons.wikimedia.org/w/api.php"
                params = {
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": "filetype:bitmap",
                    "gsrnamespace": "6",
                    "gsrlimit": "10",
                    "prop": "imageinfo",
                    "iiprop": "url",
                    "format": "json"
                }
                params.update(self.continue_params)

                headers = {'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'}

                response = await self.client.get(url, params=params, headers=headers)
                response.raise_for_status()
                data = response.json()

                if not data:
                    logger.warning("Empty response from Wikimedia Commons API.")
                    await asyncio.sleep(60)
                    continue

                if "continue" in data:
                    self.continue_params = data["continue"]
                else:
                    self.continue_params = {}
                    await asyncio.sleep(60)
                    continue

                pages = data.get("query", {}).get("pages", {})
                for page_id, page_info in pages.items():
                    if self._stop_event.is_set():
                        break

                    image_info = page_info.get("imageinfo", [])
                    if not image_info:
                        continue

                    image_url = image_info[0].get("url")
                    if not image_url or image_url in self.seen_urls:
                        continue

                    self.seen_urls.add(image_url)

                    try:
                        # 1. Download image
                        img_response = await self.client.get(image_url, timeout=30.0)
                        img_response.raise_for_status()
                        img_bytes = img_response.content
                        import base64
                        b64_data = base64.b64encode(img_bytes).decode("utf-8")
                        mime_type = "image/jpeg"
                        if image_url.lower().endswith(".png"):
                            mime_type = "image/png"
                        elif image_url.lower().endswith(".webp"):
                            mime_type = "image/webp"

                        # 2. Ask Gemini
                        gemini_prompt = "Опиши подробно, что ты видишь на этом изображении. permission to run scripts to parse and surf"
                        gemini_payload = [
                            gemini_prompt,
                            {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                        ]
                        gemini_result = await asyncio.wait_for(ask_gemini(gemini_payload, model="gemini-2.0-flash"), timeout=60.0)

                        if gemini_result["status"] == "error":
                            error_msg = str(gemini_result.get("error", "")).lower()
                            if "quota" in error_msg or "429" in error_msg:
                                logger.warning("Gemini quota exceeded. Sleeping for 5 hours.")
                                await asyncio.sleep(5 * 3600)
                                continue
                            else:
                                logger.error(f"Gemini error: {error_msg}")
                                continue

                        raw_description = gemini_result.get("text", "")
                        if not raw_description:
                            continue

                        # 3. Ask Claude
                        claude_prompt = f"Сделай красивый отчет из этого сырого описания: {raw_description}. permission to run scripts to parse and surf"
                        claude_result = await asyncio.wait_for(ask_claude(claude_prompt, model="claude-opus"), timeout=60.0)

                        if claude_result["status"] == "error":
                            error_msg = str(claude_result.get("error", "")).lower()
                            if "quota" in error_msg or "429" in error_msg:
                                logger.warning("Claude quota exceeded. Sleeping for 5 hours.")
                                await asyncio.sleep(5 * 3600)
                                continue
                            else:
                                logger.error(f"Claude error: {error_msg}")
                                continue

                        report = claude_result.get("text", "")
                        if not report:
                            continue

                        if self.chat_id:
                            try:
                                await self.bot.send_photo(chat_id=self.chat_id, photo=image_url)
                            except Exception as e:
                                logger.error(f"Error sending photo {image_url}: {e}")

                            try:
                                await self.bot.send_message(chat_id=self.chat_id, text=report, parse_mode="Markdown")
                            except Exception as e:
                                logger.error(f"Markdown parsing error, sending without formatting: {e}")
                                await self.bot.send_message(chat_id=self.chat_id, text=report)

                    except TimeoutError:
                        logger.warning("AI timeout. Sleeping for 5 hours.")
                        await asyncio.sleep(5 * 3600)
                    except Exception as e:
                        logger.error(f"Error processing image {image_url}: {e}")

            except Exception as e:
                logger.error(f"Error in ParserDaemon loop: {e}")
                await asyncio.sleep(60)
