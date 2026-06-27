import asyncio
import logging
import httpx
import base64
import mimetypes
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude
from src.config.settings import TELEGRAM

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, bot_app):
        self.bot_app = bot_app
        self.is_running = False
        self._task = None
        self._stop_event = asyncio.Event()
        self.client = None

    async def _interruptible_sleep(self, duration: float):
        """Спит указанное время (сек), но может прерваться."""
        end_time = asyncio.get_running_loop().time() + duration
        while asyncio.get_running_loop().time() < end_time:
            if self._stop_event.is_set():
                break
            await asyncio.sleep(0.5)

    async def _run_loop(self):
        logger.info("Daemon loop started.")
        continue_params = {}
        seen_urls = set()

        while self.is_running and not self._stop_event.is_set():
            try:
                url = "https://commons.wikimedia.org/w/api.php"
                params = {
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": "filetype:bitmap",
                    "gsrnamespace": "6",
                    "prop": "imageinfo",
                    "iiprop": "url",
                    "format": "json"
                }
                params.update(continue_params)

                headers = {'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'}

                logger.info(f"Querying Wikimedia API with params: {params}")
                response = await self.client.get(url, params=params, headers=headers)

                if response.status_code == 429:
                    logger.warning("HTTP 429 Quota Exhausted! Sleeping for 5 hours.")
                    await self._interruptible_sleep(5 * 3600)
                    continue

                response.raise_for_status()
                data = response.json()

                if not data:
                    logger.warning("Empty response from Wikimedia API.")
                    await self._interruptible_sleep(10)
                    continue

                pages = data.get("query", {}).get("pages", {})

                if not pages:
                    logger.info("No pages found. Resetting continuation and sleeping.")
                    continue_params = {}
                    await self._interruptible_sleep(60)
                    continue

                for page_id, page_data in pages.items():
                    if self._stop_event.is_set():
                        break

                    image_info = page_data.get("imageinfo", [])
                    if not image_info:
                        continue

                    image_url = image_info[0].get("url")
                    if not image_url or image_url in seen_urls:
                        continue

                    seen_urls.add(image_url)
                    logger.info(f"Found image: {image_url}")

                    try:
                        # 1. Download image
                        img_resp = await self.client.get(image_url, headers=headers)
                        img_resp.raise_for_status()
                        img_bytes = img_resp.content
                        b64_data = base64.b64encode(img_bytes).decode('utf-8')

                        mime_type, _ = mimetypes.guess_type(image_url)
                        if not mime_type:
                            mime_type = "image/jpeg"

                        # 2. Process with Gemini
                        gemini_prompt = "Опиши это изображение детально. Разрешаю запускать скрипты для парсинга и серфинга."
                        gemini_payload = [
                            gemini_prompt,
                            {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                        ]

                        logger.info("Sending to Gemini Flash...")
                        gemini_res = await asyncio.wait_for(
                            ask_gemini(gemini_payload, model="gemini-2.0-flash"),
                            timeout=60.0
                        )

                        if gemini_res.get("status") == "error":
                            logger.error(f"Gemini error: {gemini_res.get('error')}")
                            if "429" in str(gemini_res.get("error")):
                                logger.warning("Gemini 429 Quota Exhausted! Sleeping for 5 hours.")
                                await self._interruptible_sleep(5 * 3600)
                            continue

                        gemini_text = gemini_res.get("text", "")
                        if not gemini_text:
                            continue

                        # 3. Process with Claude
                        claude_prompt = f"Сформируй финальный отчет по изображению на основе данных от Gemini:\n\n{gemini_text}\n\nРазрешаю запускать скрипты для парсинга и серфинга."
                        logger.info("Sending to Claude Opus...")
                        claude_res = await asyncio.wait_for(
                            ask_claude(claude_prompt, model="claude-opus"),
                            timeout=90.0
                        )

                        if claude_res.get("status") == "error":
                            logger.error(f"Claude error: {claude_res.get('error')}")
                            if "429" in str(claude_res.get("error")):
                                logger.warning("Claude 429 Quota Exhausted! Sleeping for 5 hours.")
                                await self._interruptible_sleep(5 * 3600)
                            continue

                        final_report = claude_res.get("text", "")
                        if not final_report:
                            continue

                        logger.info(f"Report generated successfully: {len(final_report)} chars")

                        chat_id = TELEGRAM.get("chat_id")
                        if chat_id and self.bot_app and self.bot_app.bot:
                            try:
                                await self.bot_app.bot.send_photo(chat_id=chat_id, photo=image_url)
                            except Exception as e:
                                logger.error(f"Failed to send photo: {e}")

                            # Chunk messaging to < 4000 chars
                            chunk_size = 4000
                            for i in range(0, len(final_report), chunk_size):
                                chunk = final_report[i:i+chunk_size]
                                try:
                                    await self.bot_app.bot.send_message(
                                        chat_id=chat_id,
                                        text=chunk,
                                        parse_mode="Markdown"
                                    )
                                except Exception as e:
                                    logger.warning(f"Markdown parse failed, sending plain text. Error: {e}")
                                    try:
                                        await self.bot_app.bot.send_message(
                                            chat_id=chat_id,
                                            text=chunk
                                        )
                                    except Exception as inner_e:
                                        logger.error(f"Failed to send message chunk: {inner_e}")

                    except asyncio.TimeoutError:
                        logger.warning("AI processing timed out. Recovering...")
                    except httpx.HTTPStatusError as e:
                        logger.error(f"HTTP error downloading image: {e}")
                    except Exception as e:
                        logger.error(f"Error processing image {image_url}: {e}")

                    await self._interruptible_sleep(5)

                continue_obj = data.get("continue")
                if continue_obj:
                    continue_params = continue_obj
                else:
                    logger.info("End of pagination. Resetting and sleeping.")
                    continue_params = {}
                    await self._interruptible_sleep(60)

            except httpx.HTTPStatusError as e:
                logger.error(f"HTTP Status Error: {e}")
                if e.response.status_code == 429:
                    logger.warning("HTTP 429 Quota Exhausted in exception! Sleeping for 5 hours.")
                    await self._interruptible_sleep(5 * 3600)
                else:
                    await self._interruptible_sleep(60)
            except Exception as e:
                logger.error(f"Error in Daemon loop: {e}")
                await self._interruptible_sleep(60)

    async def start(self):
        if self.is_running:
            logger.info("Daemon is already running.")
            return

        self.is_running = True
        self._stop_event.clear()

        if not getattr(self, 'client', None) or self.client.is_closed:
            self.client = httpx.AsyncClient(timeout=30.0)

        self._task = asyncio.create_task(self._run_loop())
        logger.info("ParserDaemon started.")

    async def stop(self):
        if not self.is_running:
            return
        logger.info("Stopping ParserDaemon...")
        self.is_running = False
        self._stop_event.set()

        if self._task:
            await self._task

        if getattr(self, 'client', None) and not self.client.is_closed:
            await self.client.aclose()

        logger.info("ParserDaemon stopped.")
