import asyncio
import logging
import base64
import mimetypes
import httpx
from src.config.settings import TELEGRAM
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, application):
        self.application = application
        self._task = None
        self._stop_event = asyncio.Event()
        self.seen_urls = set()
        self.client = None

    async def start(self):
        if self._task is None:
            self._stop_event.clear()
            if getattr(self, 'client', None) and self.client.is_closed:
                self.client = None
            if not self.client:
                self.client = httpx.AsyncClient(
                    timeout=30.0,
                    headers={'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'}
                )
            self._task = asyncio.create_task(self._run())

    async def stop(self):
        self._stop_event.set()
        if self._task:
            await self._task
            self._task = None
        if self.client and not self.client.is_closed:
            await self.client.aclose()
            self.client = None

    async def _run(self):
        chat_id = TELEGRAM.get("chat_id")
        api_url = "https://commons.wikimedia.org/w/api.php"
        continue_params = {}

        while not self._stop_event.is_set():
            try:
                params = {
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrsearch": "filetype:bitmap",
                    "gsrnamespace": "6",
                    "gsrlimit": "10",
                    "prop": "imageinfo",
                    "iiprop": "url",
                }
                params.update(continue_params)

                resp = await self.client.get(api_url, params=params, timeout=30.0)
                if resp.status_code != 200:
                    logger.error(f"Wikimedia API returned {resp.status_code}")
                    await asyncio.sleep(60)
                    continue

                data = resp.json()
                if not data:
                    logger.warning("Empty response from Wikimedia API")
                    await asyncio.sleep(60)
                    continue

                if "continue" in data:
                    continue_params = data["continue"]
                else:
                    continue_params = {}

                pages = data.get("query", {}).get("pages", {})
                for page_id, page_info in pages.items():
                    if self._stop_event.is_set():
                        break

                    imageinfo = page_info.get("imageinfo", [{}])[0]
                    url = imageinfo.get("url")

                    if not url or url in self.seen_urls:
                        await asyncio.sleep(0.1)
                        continue

                    self.seen_urls.add(url)

                    try:
                        img_resp = await self.client.get(url, timeout=30.0)
                        if img_resp.status_code != 200:
                            continue
                    except Exception as e:
                        logger.error(f"Error downloading image: {e}")
                        continue

                    mime_type, _ = mimetypes.guess_type(url)
                    if not mime_type:
                        mime_type = "image/jpeg"

                    b64_data = base64.b64encode(img_resp.content).decode("utf-8")

                    gemini_prompt = "Describe this image in detail. You have permission to run scripts to parse and surf."
                    payload = [
                        gemini_prompt,
                        {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                    ]

                    try:
                        gemini_res = await asyncio.wait_for(ask_gemini(payload, model="gemini-2.0-flash"), timeout=60.0)
                    except TimeoutError:
                        logger.error("Gemini timed out")
                        continue
                    except Exception as e:
                        logger.error(f"Gemini error: {e}")
                        continue

                    if gemini_res.get("status") == "error":
                        err_msg = gemini_res.get("error", "").lower()
                        if "429" in err_msg or "quota" in err_msg:
                            logger.warning("Quota exhausted, sleeping 5 hours")
                            await asyncio.sleep(5 * 3600)
                            continue

                    gemini_text = gemini_res.get("text", "")
                    if "429" in gemini_text or "quota" in gemini_text.lower():
                        logger.warning("Quota exhausted (in text), sleeping 5 hours")
                        await asyncio.sleep(5 * 3600)
                        continue

                    claude_prompt = f"Based on this raw description and image, create a well-structured report. You have permission to run scripts to parse and surf. Direct image URL: {url}\n\nDescription:\n{gemini_text}"
                    try:
                        claude_res = await asyncio.wait_for(ask_claude(claude_prompt, model="claude-opus"), timeout=60.0)
                    except TimeoutError:
                        logger.error("Claude timed out")
                        continue
                    except Exception as e:
                        logger.error(f"Claude error: {e}")
                        continue

                    claude_text = claude_res.get("text", "")

                    if chat_id and claude_text:
                        try:
                            await self.application.bot.send_photo(chat_id=chat_id, photo=url)
                            try:
                                await self.application.bot.send_message(chat_id=chat_id, text=claude_text, parse_mode="Markdown")
                            except Exception as e:
                                logger.warning(f"Failed to send Markdown message: {e}")
                                await self.application.bot.send_message(chat_id=chat_id, text=claude_text)
                        except Exception as e:
                            logger.error(f"Failed to send photo/message to Telegram: {e}")

                if not pages:
                    await asyncio.sleep(5)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Daemon error: {e}")
                await asyncio.sleep(10)
