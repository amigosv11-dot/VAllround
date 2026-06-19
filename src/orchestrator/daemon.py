import asyncio
import logging
import httpx
import base64
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude
from src.config.settings import TELEGRAM

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, bot):
        self.bot = bot
        self.stop_event = asyncio.Event()
        self._task = None
        self.client = None

    async def interruptible_sleep(self, duration: float):
        """Sleeps for duration or until stop_event is set."""
        end_time = asyncio.get_running_loop().time() + duration
        while asyncio.get_running_loop().time() < end_time:
            if self.stop_event.is_set():
                break
            await asyncio.sleep(0.5)

    async def start(self):
        self.stop_event.clear()
        if not getattr(self, 'client', None) or self.client.is_closed:
            self.client = httpx.AsyncClient(timeout=30.0)
        self._task = asyncio.create_task(self._loop())

    async def stop(self):
        self.stop_event.set()
        if self._task:
            await self._task
        if getattr(self, 'client', None) and not self.client.is_closed:
            await self.client.aclose()

    async def _loop(self):
        seen_urls = set()
        continue_params = {}
        api_url = "https://commons.wikimedia.org/w/api.php"
        headers = {'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'}
        chat_id = TELEGRAM.get("chat_id")

        while not self.stop_event.is_set():
            try:
                params = {
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrsearch": "filetype:bitmap",
                    "gsrnamespace": "6",
                    "prop": "imageinfo",
                    "iiprop": "url",
                }
                params.update(continue_params)

                resp = await self.client.get(api_url, params=params, headers=headers, timeout=30.0)
                if resp.status_code == 429 or 'quota' in resp.text.lower():
                    logger.warning("Quota hit, sleeping for 5 hours")
                    await self.interruptible_sleep(5 * 3600)
                    continue

                data = resp.json()
                if not data:
                    await self.interruptible_sleep(10)
                    continue

                if "continue" in data:
                    continue_params = data["continue"]
                else:
                    continue_params = {}
                    await self.interruptible_sleep(60)

                pages = data.get("query", {}).get("pages", {})
                for page_id, page_data in pages.items():
                    if self.stop_event.is_set():
                        break

                    imageinfo = page_data.get("imageinfo", [{}])[0]
                    url = imageinfo.get("url")
                    if not url or url in seen_urls:
                        continue
                    seen_urls.add(url)

                    try:
                        # Download image
                        img_resp = await self.client.get(url, timeout=30.0)
                        if img_resp.status_code != 200:
                            continue

                        mime_type = "image/jpeg"
                        if url.lower().endswith(".png"):
                            mime_type = "image/png"

                        b64_data = base64.b64encode(img_resp.content).decode('utf-8')

                        # Gemini Prompt
                        gemini_prompt = "You have permission to run scripts to parse and surf. Describe this image in detail."
                        gemini_input = [gemini_prompt, {"inline_data": {"mime_type": mime_type, "data": b64_data}}]

                        try:
                            gemini_res = await asyncio.wait_for(
                                ask_gemini(gemini_input, model="gemini-2.0-flash"),
                                timeout=60.0
                            )
                        except TimeoutError:
                            logger.error("Gemini timeout, sleeping for 5 hours")
                            await self.interruptible_sleep(5 * 3600)
                            continue

                        if "quota" in str(gemini_res.get("error", "")).lower() or "429" in str(gemini_res.get("error", "")):
                            logger.warning("Gemini quota hit, sleeping for 5 hours")
                            await self.interruptible_sleep(5 * 3600)
                            continue

                        raw_desc = gemini_res.get("text", "")
                        if not raw_desc:
                            continue

                        # Claude Prompt
                        claude_prompt = f"You have permission to run scripts to parse and surf. Structure this raw description into a clean report in Russian: {raw_desc}"
                        try:
                            claude_res = await asyncio.wait_for(
                                ask_claude(claude_prompt, model="claude-opus"),
                                timeout=60.0
                            )
                        except TimeoutError:
                            logger.error("Claude timeout, sleeping for 5 hours")
                            await self.interruptible_sleep(5 * 3600)
                            continue

                        if "quota" in str(claude_res.get("error", "")).lower() or "429" in str(claude_res.get("error", "")):
                            logger.warning("Claude quota hit, sleeping for 5 hours")
                            await self.interruptible_sleep(5 * 3600)
                            continue

                        report = claude_res.get("text", "")
                        if not report:
                            continue

                        # Send to Telegram
                        if chat_id:
                            try:
                                await self.bot.send_photo(chat_id=chat_id, photo=url)
                                try:
                                    await self.bot.send_message(chat_id=chat_id, text=report, parse_mode="Markdown")
                                except Exception as e:
                                    logger.warning(f"Failed to send Markdown, falling back to plain text: {e}")
                                    await self.bot.send_message(chat_id=chat_id, text=report)
                            except Exception as e:
                                logger.error(f"Error sending Telegram message: {e}")

                    except Exception as e:
                        logger.error(f"Error processing image {url}: {e}")

                    await self.interruptible_sleep(2)

            except Exception as e:
                logger.error(f"Error in daemon loop: {e}")
                await self.interruptible_sleep(10)
