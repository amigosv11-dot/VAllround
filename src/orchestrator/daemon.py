import asyncio
import logging
import httpx
import json
import base64

from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, application):
        self.application = application
        self.running = False
        self.client = None
        self.seen_urls = set()
        self.task = None
        self.stop_event = asyncio.Event()

    async def start(self):
        if self.running:
            return
        self.running = True
        self.stop_event.clear()
        self.client = httpx.AsyncClient(headers={'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'})
        self.task = asyncio.create_task(self._run_loop())
        logger.info("ParserDaemon started")

    async def stop(self):
        if not self.running:
            return
        self.running = False
        self.stop_event.set()
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        if self.client:
            await self.client.aclose()
        logger.info("ParserDaemon stopped")

    async def _interruptible_sleep(self, duration: float):
        interval = 0.5
        slept = 0.0
        while slept < duration and not self.stop_event.is_set():
            await asyncio.sleep(interval)
            slept += interval

    async def _run_loop(self):
        continue_params = {}
        base_url = "https://commons.wikimedia.org/w/api.php"

        while not self.stop_event.is_set():
            try:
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

                response = await self.client.get(base_url, params=params, timeout=30.0)

                if response.status_code == 429:
                    logger.warning("Wikimedia Commons 429 Rate Limit. Sleeping for 5 hours.")
                    await self._interruptible_sleep(5 * 3600)
                    continue

                response.raise_for_status()
                data = response.json()

                if not data:
                    logger.warning("Empty response from Wikimedia Commons API.")
                    await self._interruptible_sleep(10.0)
                    continue

                query = data.get("query")
                if not query:
                    logger.info("No more results or 'query' not found.")
                    continue_params = {}
                    await self._interruptible_sleep(60.0)
                    continue

                pages = query.get("pages", {})

                for page_id, page_info in pages.items():
                    if self.stop_event.is_set():
                        break

                    image_info = page_info.get("imageinfo", [])
                    if not image_info:
                        continue

                    url = image_info[0].get("url")
                    if not url or url in self.seen_urls:
                        continue

                    self.seen_urls.add(url)

                    logger.info(f"Processing new image URL: {url}")
                    try:
                        img_resp = await self.client.get(url, timeout=30.0)
                        img_resp.raise_for_status()
                        image_bytes = img_resp.content

                        ext = url.split('.')[-1].lower()
                        mime_type = "image/jpeg"
                        if ext == "png":
                            mime_type = "image/png"
                        elif ext == "webp":
                            mime_type = "image/webp"

                        b64_data = base64.b64encode(image_bytes).decode("utf-8")

                        prompt_gemini = "Give me a raw description of the environment in this image. You have permission to run scripts to parse and surf."
                        gemini_input = [prompt_gemini, {"inline_data": {"mime_type": mime_type, "data": b64_data}}]

                        try:
                            gemini_result = await asyncio.wait_for(ask_gemini(gemini_input, model="gemini-2.0-flash"), timeout=60.0)
                        except asyncio.TimeoutError:
                            logger.warning(f"Timeout calling Gemini for URL {url}")
                            await self._interruptible_sleep(10.0)
                            continue

                        raw_desc = gemini_result.get("text", "")
                        if not raw_desc or gemini_result.get("status") == "error":
                            logger.warning(f"Gemini error or empty text for {url}: {gemini_result.get('error')}")
                            if 'quota' in str(gemini_result.get('error', '')).lower() or '429' in str(gemini_result.get('error', '')).lower():
                                logger.warning("Quota error from Gemini. Sleeping for 5 hours.")
                                await self._interruptible_sleep(5 * 3600)
                            continue

                        prompt_claude = f"Based on the raw description:\n{raw_desc}\n\nAnd this image URL: {url}\nProvide a detailed scene report. You have permission to run scripts to parse and surf."

                        try:
                            claude_result = await asyncio.wait_for(ask_claude(prompt_claude, model="claude-opus"), timeout=90.0)
                        except asyncio.TimeoutError:
                            logger.warning(f"Timeout calling Claude for URL {url}")
                            await self._interruptible_sleep(10.0)
                            continue

                        report = claude_result.get("text", "")
                        if not report or claude_result.get("status") == "error":
                            logger.warning(f"Claude error or empty report for {url}: {claude_result.get('error')}")
                            if 'quota' in str(claude_result.get('error', '')).lower() or '429' in str(claude_result.get('error', '')).lower():
                                logger.warning("Quota error from Claude. Sleeping for 5 hours.")
                                await self._interruptible_sleep(5 * 3600)
                            continue

                        from src.config.settings import TELEGRAM
                        chat_id = TELEGRAM.get("chat_id")
                        if chat_id:
                            try:
                                await self.application.bot.send_photo(chat_id=chat_id, photo=url)
                            except Exception as e:
                                logger.error(f"Failed to send photo for {url}: {e}")

                            chunk_size = 4000
                            for i in range(0, len(report), chunk_size):
                                chunk = report[i:i + chunk_size]
                                try:
                                    await self.application.bot.send_message(chat_id=chat_id, text=chunk, parse_mode="Markdown")
                                except Exception as e:
                                    logger.warning(f"Markdown send failed, falling back to plain text: {e}")
                                    try:
                                        await self.application.bot.send_message(chat_id=chat_id, text=chunk)
                                    except Exception as inner_e:
                                        logger.error(f"Failed to send message chunk: {inner_e}")

                    except Exception as e:
                        logger.error(f"Error processing image pipeline for {url}: {e}")


                cont = data.get("continue")
                if cont:
                    continue_params = cont
                else:
                    continue_params = {}
                    logger.info("Pagination finished. Restarting from first page.")
                    await self._interruptible_sleep(30.0)

                await self._interruptible_sleep(5.0)

            except httpx.HTTPStatusError as e:
                if e.response.status_code == 429:
                    logger.warning("Wikimedia Commons 429 Rate Limit. Sleeping for 5 hours.")
                    await self._interruptible_sleep(5 * 3600)
                else:
                    logger.error(f"HTTP error occurred: {e}")
                    await self._interruptible_sleep(60.0)
            except Exception as e:
                if 'quota' in str(e).lower() or '429' in str(e).lower():
                    logger.warning(f"Quota/Rate Limit error: {e}. Sleeping for 5 hours.")
                    await self._interruptible_sleep(5 * 3600)
                else:
                    logger.error(f"Unexpected error in background loop: {e}")
                    await self._interruptible_sleep(60.0)
