import asyncio
import logging
import httpx
import base64
from src.config.settings import TELEGRAM
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, bot):
        self.bot = bot
        self._stop_event = asyncio.Event()
        self._task = None
        self.client = None
        self.seen_urls = set()
        self.chat_id = TELEGRAM.get("chat_id")

    async def _interruptible_sleep(self, duration: float) -> bool:
        """Sleeps in small chunks checking stop event. Returns True if interrupted."""
        chunk = 0.5
        waited = 0.0
        while waited < duration:
            if self._stop_event.is_set():
                return True
            await asyncio.sleep(chunk)
            waited += chunk
        return False

    async def start(self):
        if self._task and not self._task.done():
            logger.warning("ParserDaemon already running")
            return
        self._stop_event.clear()
        if not getattr(self, 'client', None) or self.client.is_closed:
            self.client = httpx.AsyncClient()
        self._task = asyncio.create_task(self._loop())
        logger.info("ParserDaemon started")

    async def stop(self):
        self._stop_event.set()
        if self._task:
            await self._task
        if getattr(self, 'client', None) and not self.client.is_closed:
            await self.client.aclose()
        logger.info("ParserDaemon stopped")


    async def _fetch_commons_images(self, continue_params=None):
        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": "filetype:bitmap",
            "gsrnamespace": "6",
            "gsrlimit": "5",
            "prop": "imageinfo",
            "iiprop": "url"
        }
        if continue_params:
            params.update(continue_params)

        headers = {'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'}
        try:
            resp = await self.client.get(url, params=params, headers=headers, timeout=30.0)
            if resp.status_code == 200:
                return resp.json()
        except Exception as e:
            logger.error(f"Error fetching from Wikimedia Commons: {e}")
        return None

    async def _loop(self):
        continue_params = {}
        while not self._stop_event.is_set():
            data = await self._fetch_commons_images(continue_params)
            if not data:
                if await self._interruptible_sleep(60): break
                continue

            pages = data.get("query", {}).get("pages", {})
            for page_id, page_data in pages.items():
                if self._stop_event.is_set():
                    break

                image_info = page_data.get("imageinfo", [])
                if not image_info:
                    continue

                image_url = image_info[0].get("url")
                if not image_url or image_url in self.seen_urls:
                    continue

                self.seen_urls.add(image_url)

                logger.info(f"Processing new image: {image_url}")

                # 1. Download Image
                try:
                    img_resp = await self.client.get(image_url, timeout=30.0)
                    if img_resp.status_code != 200:
                        continue
                    img_bytes = img_resp.content
                    mime_type = "image/jpeg"
                    if image_url.lower().endswith(".png"):
                        mime_type = "image/png"
                    elif image_url.lower().endswith(".webp"):
                        mime_type = "image/webp"
                    b64_data = base64.b64encode(img_bytes).decode("utf-8")
                except Exception as e:
                    logger.error(f"Error downloading image: {e}")
                    continue

                # 2. Ask Gemini
                gemini_prompt = "Describe this image in detail. You have permission to run scripts to parse and surf."
                gemini_input = [
                    gemini_prompt,
                    {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                ]
                try:
                    gemini_res = await asyncio.wait_for(
                        ask_gemini(gemini_input, model="gemini-2.0-flash"),
                        timeout=60.0
                    )
                except TimeoutError:
                    logger.error("Gemini API timed out")
                    continue
                except Exception as e:
                    logger.error(f"Gemini API error: {e}")
                    # Check quota
                    if "429" in str(e) or "quota" in str(e).lower():
                        logger.warning("Quota exhausted, sleeping for 5 hours")
                        if await self._interruptible_sleep(5 * 3600):
                            break
                    continue

                gemini_text = gemini_res.get("text")
                if not gemini_text:
                    continue

                # 3. Ask Claude
                claude_prompt = f"Here is a raw description of an image from Gemini: {gemini_text}\n\nImage URL: {image_url}\n\nPlease provide a well-structured report. You have permission to run scripts to parse and surf."
                try:
                    claude_res = await asyncio.wait_for(
                        ask_claude(claude_prompt, model="claude-opus"),
                        timeout=90.0
                    )
                except TimeoutError:
                    logger.error("Claude API timed out")
                    continue
                except Exception as e:
                    logger.error(f"Claude API error: {e}")
                    if "429" in str(e) or "quota" in str(e).lower():
                        logger.warning("Quota exhausted, sleeping for 5 hours")
                        if await self._interruptible_sleep(5 * 3600):
                            break
                    continue

                final_report = claude_res.get("text")
                if final_report and self.chat_id:
                    try:
                        await self.bot.send_photo(chat_id=self.chat_id, photo=image_url)
                        try:
                            await self.bot.send_message(chat_id=self.chat_id, text=final_report, parse_mode="Markdown")
                        except Exception as markdown_err:
                            logger.warning(f"Failed to send with Markdown, fallback to plain text: {markdown_err}")
                            await self.bot.send_message(chat_id=self.chat_id, text=final_report)
                    except Exception as msg_err:
                        logger.error(f"Failed to send messages to Telegram: {msg_err}")

                if await self._interruptible_sleep(5):
                    break

            if self._stop_event.is_set():
                break

            continue_info = data.get("continue")
            if continue_info:
                continue_params = continue_info
            else:
                continue_params = {}
                if await self._interruptible_sleep(60):
                    break
