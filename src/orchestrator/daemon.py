import asyncio
import logging
import base64
import mimetypes
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude
from src.config.settings import TELEGRAM

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, application):
        self.application = application
        self._task = None
        self._stop_event = asyncio.Event()
        self.client = None

    def start(self):
        if self._task and not self._task.done():
            logger.info("ParserDaemon is already running.")
            return

        self._stop_event.clear()

        import httpx
        if getattr(self, 'client', None) and self.client.is_closed:
            self.client = httpx.AsyncClient(timeout=30.0)
        elif not getattr(self, 'client', None):
            self.client = httpx.AsyncClient(timeout=30.0)

        self._task = asyncio.create_task(self._run())
        logger.info("ParserDaemon started.")

    async def stop(self):
        if not self._task or self._task.done():
            return

        logger.info("Stopping ParserDaemon...")
        self._stop_event.set()
        await self._task

        if self.client and not self.client.is_closed:
            await self.client.aclose()
            self.client = None

        logger.info("ParserDaemon stopped.")

    async def _interruptible_sleep(self, duration: float) -> bool:
        """Sleeps for duration seconds, returning True if interrupted by stop event."""
        intervals = duration / 0.5
        for _ in range(int(intervals)):
            if self._stop_event.is_set():
                return True
            await asyncio.sleep(0.5)
        # Remaining time
        remainder = duration % 0.5
        if remainder > 0:
            if self._stop_event.is_set():
                return True
            await asyncio.sleep(remainder)
        return self._stop_event.is_set()

    async def _run(self):
        continue_params = {}
        seen_urls = set()

        while not self._stop_event.is_set():
            try:
                params = {
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrsearch": "Bangladesh street",
                    "gsrnamespace": "6",
                    "gsrlimit": "10",
                    "prop": "imageinfo",
                    "iiprop": "url",
                }
                params.update(continue_params)
                headers = {'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'}

                response = await self.client.get("https://commons.wikimedia.org/w/api.php", params=params, headers=headers)

                if response.status_code == 429 or 'quota' in response.text.lower():
                    logger.warning("Quota exhausted, sleeping for 5 hours.")
                    if await self._interruptible_sleep(5 * 3600):
                        break
                    continue

                response.raise_for_status()
                data = response.json()

                if not data:
                    logger.warning("Empty data received.")
                    if await self._interruptible_sleep(60):
                        break
                    continue

                pages = data.get('query', {}).get('pages', {})
                for page_id, page_info in pages.items():
                    if self._stop_event.is_set():
                        break

                    imageinfo = page_info.get('imageinfo', [])
                    if not imageinfo:
                        continue

                    url = imageinfo[0].get('url')
                    if not url or url in seen_urls:
                        continue

                    seen_urls.add(url)
                    logger.info(f"Processing image: {url}")

                    try:
                        img_response = await self.client.get(url)
                        img_response.raise_for_status()
                        img_bytes = img_response.content

                        mime_type, _ = mimetypes.guess_type(url)
                        if not mime_type:
                            mime_type = "image/jpeg"

                        b64_data = base64.b64encode(img_bytes).decode("utf-8")

                        gemini_prompt = "Опиши подробно, что изображено на этом фото из Бангладеш."
                        gemini_input = [
                            gemini_prompt,
                            {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                        ]

                        gemini_result = await asyncio.wait_for(ask_gemini(gemini_input, model="gemini-2.0-flash"), timeout=60.0)
                        raw_description = gemini_result.get("text")

                        if not raw_description:
                            logger.warning("Gemini returned empty description.")
                            continue

                        claude_prompt = f"На основе этого описания фото из Бангладеш: '{raw_description}', составь подробное и структурированное описание окружения для постановки реалистичной сцены."
                        claude_result = await asyncio.wait_for(ask_claude(claude_prompt, model="claude-opus"), timeout=120.0)
                        final_report = claude_result.get("text")

                        if not final_report:
                            logger.warning("Claude returned empty report.")
                            continue

                        logger.info(f"Generated report for {url}")
                        chat_id = TELEGRAM.get("chat_id")
                        if chat_id and self.application:
                            try:
                                await self.application.bot.send_photo(chat_id=chat_id, photo=url)
                                try:
                                    await self.application.bot.send_message(
                                        chat_id=chat_id,
                                        text=f"[{url}]({url})\n\n{final_report}",
                                        parse_mode="Markdown"
                                    )
                                except Exception as e_md:
                                    logger.warning(f"Markdown parsing failed, falling back to plain text: {e_md}")
                                    await self.application.bot.send_message(
                                        chat_id=chat_id,
                                        text=f"{url}\n\n{final_report}"
                                    )
                            except Exception as e_msg:
                                logger.error(f"Error sending Telegram message: {e_msg}")

                    except asyncio.TimeoutError:
                        logger.error("AI model API timeout, skipping image.")
                    except Exception as e:
                        logger.error(f"Error processing image {url}: {e}")

                if self._stop_event.is_set():
                    break

                continue_data = data.get('continue')
                if continue_data:
                    continue_params = continue_data
                else:
                    logger.info("Pagination ended. Resetting.")
                    continue_params = {}
                    if await self._interruptible_sleep(600):
                        break

            except Exception as e:
                logger.error(f"Error in ParserDaemon API loop: {e}")
                if await self._interruptible_sleep(60):
                    break
