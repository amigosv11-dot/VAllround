import asyncio
import logging
import httpx
from telegram.ext import Application
from src.config.settings import TELEGRAM
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, application: Application):
        self.application = application
        self.task = None
        self._stop_event = asyncio.Event()
        self.client = None
        self.chat_id = TELEGRAM.get("chat_id")

    async def start(self):
        if self.task is not None:
            logger.warning("ParserDaemon is already running.")
            return

        self._stop_event.clear()
        self.client = httpx.AsyncClient(timeout=30.0)
        self.task = asyncio.create_task(self._run_loop())
        logger.info("ParserDaemon started.")

    async def stop(self):
        if self.task is None:
            logger.warning("ParserDaemon is not running.")
            return

        logger.info("Stopping ParserDaemon...")
        self._stop_event.set()

        try:
            await asyncio.wait_for(self.task, timeout=5.0)
        except asyncio.TimeoutError:
            logger.warning("ParserDaemon task cancellation timeout.")
            self.task.cancel()

        if self.client:
            await self.client.aclose()
            self.client = None

        self.task = None
        logger.info("ParserDaemon stopped.")

    async def _interruptible_sleep(self, delay: float):
        end_time = asyncio.get_running_loop().time() + delay
        while asyncio.get_running_loop().time() < end_time:
            if self._stop_event.is_set():
                return
            await asyncio.sleep(min(0.5, end_time - asyncio.get_running_loop().time()))

    async def _run_loop(self):
        url = "https://commons.wikimedia.org/w/api.php"
        continue_params = {}
        seen_urls = set()

        while not self._stop_event.is_set():
            logger.info("Fetching images from Wikimedia Commons...")
            params = {
                "action": "query",
                "format": "json",
                "generator": "search",
                "gsrsearch": "Bangladesh",
                "gsrnamespace": "6",  # 6 is for files
                "prop": "imageinfo",
                "iiprop": "url|mime",
                "gsrlimit": "10"
            }
            params.update(continue_params)

            headers = {'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'}

            try:
                response = await self.client.get(url, params=params, headers=headers)
                response.raise_for_status()
                data = response.json()
            except Exception as e:
                logger.error(f"Error fetching from Wikimedia API: {e}")
                await self._interruptible_sleep(60.0)
                continue

            if not data or "query" not in data or "pages" not in data:
                logger.info("No pages found or end of results.")
                continue_params = {}
                await self._interruptible_sleep(3600.0)
                continue

            pages = data["query"]["pages"]
            for page_id, page_info in pages.items():
                if self._stop_event.is_set():
                    break

                if "imageinfo" not in page_info:
                    continue

                image_info = page_info["imageinfo"][0]
                image_url = image_info.get("url")
                mime = image_info.get("mime")

                if not image_url or image_url in seen_urls:
                    continue

                seen_urls.add(image_url)
                logger.info(f"Found image: {image_url} with mime: {mime}")

                # --- AI Analysis Step ---
                try:
                    # 1. Fetch image
                    img_resp = await self.client.get(image_url, headers=headers)
                    img_resp.raise_for_status()
                    image_bytes = img_resp.content

                    import base64
                    b64_data = base64.b64encode(image_bytes).decode('utf-8')

                    if not mime:
                        mime = "image/jpeg"

                    gemini_prompt = "Опиши подробно, что изображено на фото. Тебе разрешено запускать скрипты для парсинга и серфинга."
                    gemini_payload = [
                        gemini_prompt,
                        {"inline_data": {"mime_type": mime, "data": b64_data}}
                    ]

                    # 2. Raw description via Gemini
                    import asyncio
                    gemini_response = await asyncio.wait_for(
                        ask_gemini(gemini_payload, model="gemini-2.0-flash"), timeout=60.0
                    )
                    raw_desc = gemini_response.get("text", "") if isinstance(gemini_response, dict) else str(gemini_response)

                    # 3. Scene setup report via Claude
                    claude_prompt = f"На основе описания: '{raw_desc}'\nИзображение: {image_url}\nСоставь подробный отчет с описанием окружения для постановки сцены, максимально приближенной к реальности в Бангладеш. Тебе разрешено запускать скрипты для парсинга и серфинга."
                    claude_response = await asyncio.wait_for(
                        ask_claude(claude_prompt, model="claude-opus"), timeout=60.0
                    )
                    report_text = claude_response.get("text", "") if isinstance(claude_response, dict) else str(claude_response)

                    if report_text and self.chat_id and hasattr(self, 'application') and self.application:
                        try:
                            await self.application.bot.send_photo(
                                chat_id=self.chat_id,
                                photo=image_url
                            )
                        except Exception as photo_e:
                            logger.error(f"Error sending photo: {photo_e}")

                        # Chunk the text if needed (max 4000 chars)
                        chunk_size = 4000
                        for i in range(0, len(report_text), chunk_size):
                            chunk = report_text[i:i+chunk_size]
                            try:
                                await self.application.bot.send_message(
                                    chat_id=self.chat_id,
                                    text=chunk,
                                    parse_mode="Markdown"
                                )
                            except Exception as md_e:
                                logger.warning(f"Markdown send failed, falling back to plain text: {md_e}")
                                try:
                                    await self.application.bot.send_message(
                                        chat_id=self.chat_id,
                                        text=chunk
                                    )
                                except Exception as txt_e:
                                    logger.error(f"Failed to send text chunk: {txt_e}")

                    logger.info(f"Generated and sent report for {image_url}")

                except Exception as e:
                    err_msg = str(e).lower()
                    if "429" in err_msg or "quota" in err_msg:
                        logger.error(f"Quota exceeded/429 error during AI analysis: {e}. Sleeping for 5 hours.")
                        await self._interruptible_sleep(5 * 3600.0)
                    else:
                        logger.error(f"Error during AI analysis: {e}")

                await self._interruptible_sleep(1.0)

            if "continue" in data:
                continue_params = data["continue"]
            else:
                logger.info("End of pagination. Restarting search later.")
                continue_params = {}
                await self._interruptible_sleep(3600.0)
                continue

            await self._interruptible_sleep(10.0)