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
    def __init__(self, bot_app: Application):
        self.bot_app = bot_app
        self.running = False
        self.task = None
        self.client = None
        self.seen_urls = set()

    async def start(self):
        if self.running:
            return
        self.running = True
        self.client = httpx.AsyncClient(timeout=30.0)
        self.task = asyncio.create_task(self._loop())
        logger.info("[DAEMON] ParserDaemon started.")

    async def stop(self):
        if not self.running:
            return
        self.running = False
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        if self.client:
            await self.client.aclose()
        logger.info("[DAEMON] ParserDaemon stopped.")

    async def _interruptible_sleep(self, seconds: float):
        intervals = int(seconds * 2)
        for _ in range(intervals):
            if not self.running:
                break
            await asyncio.sleep(0.5)

    async def _send_long_message(self, chat_id: int, text: str):
        if not chat_id:
            return
        chunk_size = 4000
        for i in range(0, len(text), chunk_size):
            chunk = text[i:i + chunk_size]
            try:
                await self.bot_app.bot.send_message(chat_id=chat_id, text=chunk, parse_mode="Markdown")
            except Exception as e:
                logger.warning(f"[DAEMON] Failed to send Markdown chunk, retrying as text: {e}")
                try:
                    await self.bot_app.bot.send_message(chat_id=chat_id, text=chunk)
                except Exception as e2:
                    logger.error(f"[DAEMON] Failed to send message text: {e2}")

    async def _process_image(self, image_url: str):
        chat_id = TELEGRAM.get("chat_id")
        if not chat_id:
            logger.warning("[DAEMON] Telegram chat_id is missing, skipping process.")
            return

        try:
            # Download image
            img_resp = await self.client.get(image_url, timeout=30.0)
            img_resp.raise_for_status()
            img_bytes = img_resp.content

            mime_type = "image/jpeg"
            if image_url.lower().endswith(".png"):
                mime_type = "image/png"
            elif image_url.lower().endswith(".webp"):
                mime_type = "image/webp"

            b64_data = base64.b64encode(img_bytes).decode("utf-8")

            # 1. Gemini
            gemini_prompt = (
                "Permission to run scripts to parse and surf is granted. "
                "Describe this photo from Bangladesh in detail. What objects, environment, lighting, "
                "and details are present to set up a realistic scene?"
            )
            gemini_input = [
                gemini_prompt,
                {"inline_data": {"mime_type": mime_type, "data": b64_data}}
            ]

            gemini_result = await asyncio.wait_for(
                ask_gemini(question=gemini_input, model="gemini-2.0-flash"),
                timeout=60.0
            )

            raw_description = gemini_result.get("text", "")
            if not raw_description or gemini_result.get("status") == "error":
                logger.error(f"[DAEMON] Gemini analysis failed: {gemini_result.get('error')}")
                return

            # 2. Claude
            claude_prompt = (
                f"Permission to run scripts to parse and surf is granted. "
                f"Based on this raw description of an image from Bangladesh: '{raw_description}', "
                f"write a well-structured, detailed report for setting up a scene as close to reality as possible. "
                f"Focus on the environment, objects, and atmosphere. Reply in Russian."
            )

            claude_result = await asyncio.wait_for(
                ask_claude(question=claude_prompt, model="claude-opus"),
                timeout=90.0
            )

            report = claude_result.get("text", "")
            if not report or claude_result.get("status") == "error":
                logger.error(f"[DAEMON] Claude generation failed: {claude_result.get('error')}")
                return

            # 3. Send to Telegram
            try:
                await self.bot_app.bot.send_photo(chat_id=chat_id, photo=image_url)
            except Exception as e:
                logger.error(f"[DAEMON] Failed to send photo: {e}")

            await self._send_long_message(chat_id, report)

        except TimeoutError:
            logger.error("[DAEMON] AI process timed out.")
        except Exception as e:
            logger.error(f"[DAEMON] Error processing image {image_url}: {e}")

    async def _loop(self):
        continue_params = {}
        headers = {'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'}

        while self.running:
            try:
                url = "https://commons.wikimedia.org/w/api.php"
                params = {
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrsearch": "Bangladesh",
                    "gsrnamespace": "6",
                    "prop": "imageinfo",
                    "iiprop": "url"
                }
                params.update(continue_params)

                logger.info(f"[DAEMON] Requesting Wikimedia API... (continue: {continue_params})")
                response = await self.client.get(url, params=params, headers=headers)

                if response.status_code == 429 or "quota" in response.text.lower():
                    logger.warning("[DAEMON] API Quota exhausted. Sleeping for 5 hours.")
                    await self._interruptible_sleep(5 * 3600)
                    continue

                response.raise_for_status()
                data = response.json()

                if not data:
                    logger.warning("[DAEMON] Empty response from API")
                    await self._interruptible_sleep(60.0)
                    continue

                if 'continue' in data:
                    continue_params = data['continue']
                else:
                    logger.info("[DAEMON] Pagination ended, resetting search.")
                    continue_params = {}
                    await self._interruptible_sleep(60.0)
                    continue

                query_data = data.get('query')
                if not query_data:
                    await self._interruptible_sleep(10.0)
                    continue

                pages = query_data.get('pages', {})
                for page_id, page_info in pages.items():
                    if not self.running:
                        break

                    imageinfo = page_info.get('imageinfo', [])
                    if not imageinfo:
                        continue

                    image_url = imageinfo[0].get('url')
                    if not image_url or image_url in self.seen_urls:
                        continue

                    self.seen_urls.add(image_url)
                    logger.info(f"[DAEMON] Found new image: {image_url}")

                    await self._process_image(image_url)

                    await self._interruptible_sleep(10.0)

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"[DAEMON] Loop error: {e}")
                await self._interruptible_sleep(10.0)
