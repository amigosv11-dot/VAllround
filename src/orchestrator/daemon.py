import asyncio
import logging
import httpx
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_photo_cb, send_message_cb):
        self._stop_event = asyncio.Event()
        self._task = None
        self.seen_urls = set()
        self.client = None
        self.send_photo_cb = send_photo_cb
        self.send_message_cb = send_message_cb

    async def _interruptible_sleep(self, duration: float):
        interval = 0.5
        elapsed = 0.0
        while elapsed < duration:
            if self._stop_event.is_set():
                break
            await asyncio.sleep(interval)
            elapsed += interval

    def start(self):
        if self._task is None:
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run())
            logger.info("ParserDaemon started")

    def stop(self):
        if self._task is not None:
            self._stop_event.set()
            self._task = None
            logger.info("ParserDaemon stopped")

    async def _run(self):
        continue_params = {}
        headers = {'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'}

        while not self._stop_event.is_set():
            if getattr(self, 'client', None) and self.client.is_closed:
                 self.client = httpx.AsyncClient(timeout=30.0)
            elif not getattr(self, 'client', None):
                 self.client = httpx.AsyncClient(timeout=30.0)

            try:
                params = {
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrsearch": "filetype:bitmap",
                    "gsrnamespace": "6",
                    "gsrlimit": "10",
                    "prop": "imageinfo",
                    "iiprop": "url|mime"
                }
                params.update(continue_params)

                resp = await self.client.get("https://commons.wikimedia.org/w/api.php", params=params, headers=headers)
                resp.raise_for_status()
                data = resp.json()

                if not data:
                    logger.warning("Empty response from Wikimedia API.")
                    await self._interruptible_sleep(10.0)
                    continue

                if "continue" in data:
                    continue_params = data["continue"]
                else:
                    continue_params = {}
                    await self._interruptible_sleep(60.0)

                pages = data.get("query", {}).get("pages", {})
                for page_id, page_info in pages.items():
                    if self._stop_event.is_set():
                        break

                    imageinfo = page_info.get("imageinfo", [])
                    if not imageinfo:
                        continue

                    img_url = imageinfo[0].get("url")
                    mime = imageinfo[0].get("mime", "image/jpeg")
                    if not img_url or img_url in self.seen_urls:
                        continue

                    self.seen_urls.add(img_url)

                    # Placeholder for AI analysis and messaging
                    logger.info(f"Found new image: {img_url}")

                    try:
                        img_resp = await self.client.get(img_url, headers=headers)
                        img_resp.raise_for_status()
                        img_bytes = img_resp.content
                        import base64
                        b64_data = base64.b64encode(img_bytes).decode("utf-8")

                        gemini_prompt = "Опиши это изображение. Тебе дано разрешение запускать скрипты для парсинга и серфинга."
                        gemini_res = await asyncio.wait_for(
                            ask_gemini(
                                question=[
                                    gemini_prompt,
                                    {"inline_data": {"mime_type": mime, "data": b64_data}}
                                ],
                                model="gemini-2.0-flash"
                            ),
                            timeout=30.0
                        )

                        raw_desc = gemini_res.get("text", "")
                        if not raw_desc:
                            continue

                        claude_prompt = f"Ты аналитик. Сформируй структурированный отчет на основе этого описания: '{raw_desc}'. Разрешение запускать скрипты для парсинга и серфинга получено."
                        claude_res = await asyncio.wait_for(
                            ask_claude(question=claude_prompt, model="claude-opus"),
                            timeout=30.0
                        )

                        report = claude_res.get("text", "")
                        if not report:
                            continue

                        try:
                            await self.send_photo_cb(photo=img_url)
                            await self.send_message_cb(text=report, parse_mode="Markdown")
                        except Exception as m_err:
                            logger.error(f"Markdown error, falling back to plain text: {m_err}")
                            await self.send_message_cb(text=report)

                    except asyncio.TimeoutError:
                        logger.error("AI inference timed out. Restarting cycle...")
                        await self._interruptible_sleep(5.0)
                        continue
                    except httpx.HTTPStatusError as e:
                        if e.response.status_code == 429:
                            logger.warning("Quota exhausted (429). Sleeping for 5 hours.")
                            await self._interruptible_sleep(5 * 3600)
                        else:
                            logger.error(f"HTTP error downloading image: {e}")
                    except Exception as e:
                         if 'quota' in str(e).lower():
                             logger.warning("Quota exhausted. Sleeping for 5 hours.")
                             await self._interruptible_sleep(5 * 3600)
                         else:
                             logger.error(f"Error processing image {img_url}: {e}")

                    await self._interruptible_sleep(2.0)

            except httpx.HTTPError as e:
                logger.error(f"HTTP error during scraping: {e}")
                await self._interruptible_sleep(30.0)
            except Exception as e:
                logger.error(f"Unexpected error in scrape loop: {e}")
                await self._interruptible_sleep(30.0)

        if self.client and not self.client.is_closed:
            await self.client.aclose()
        logger.info("ParserDaemon task exiting naturally")
