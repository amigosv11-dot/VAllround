import asyncio
import logging
import httpx
import base64
from typing import Callable, Awaitable, Optional

from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, callback: Callable[[str, bytes, str], Awaitable[None]]):
        self.callback = callback
        self.stop_event = asyncio.Event()
        self._task: Optional[asyncio.Task] = None
        self.seen_urls = set()
        self.client: Optional[httpx.AsyncClient] = None

    async def _interruptible_sleep(self, seconds: float):
        """Sleeps for a given number of seconds, checking stop_event every 0.5s."""
        intervals = int(seconds / 0.5)
        for _ in range(intervals):
            if self.stop_event.is_set():
                break
            await asyncio.sleep(0.5)
        rem = seconds % 0.5
        if rem > 0 and not self.stop_event.is_set():
            await asyncio.sleep(rem)

    def start(self):
        if self._task is not None and not self._task.done():
            logger.warning("ParserDaemon is already running")
            return

        if getattr(self, 'client', None) is None or self.client.is_closed:
            self.client = httpx.AsyncClient(
                timeout=30.0,
                headers={'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'}
            )

        self.stop_event.clear()
        self._task = asyncio.create_task(self._run())

    async def stop(self):
        self.stop_event.set()
        if self._task:
            await self._task
            self._task = None
        if self.client and not self.client.is_closed:
            await self.client.aclose()

    async def _run(self):
        continue_params = {}
        try:
            while not self.stop_event.is_set():
                params = {
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrsearch": "high quality photo Bangladesh",
                    "gsrnamespace": "6",
                    "gsrlimit": "10",
                    "prop": "imageinfo",
                    "iiprop": "url|mime",
                }
                params.update(continue_params)

                try:
                    response = await self.client.get("https://commons.wikimedia.org/w/api.php", params=params)
                    if response.status_code == 429:
                        logger.warning("Rate limited (HTTP 429). Sleeping for 5 hours.")
                        await self._interruptible_sleep(5 * 3600)
                        continue

                    response.raise_for_status()
                    data = response.json()

                    if not data:
                        await self._interruptible_sleep(10)
                        continue

                    pages = data.get("query", {}).get("pages", {})
                    if not pages:
                        logger.info("No pages found in response. Resetting pagination and sleeping.")
                        continue_params = {}
                        await self._interruptible_sleep(300)
                        continue

                    for page_id, page_info in pages.items():
                        if self.stop_event.is_set():
                            break

                        image_info = page_info.get("imageinfo", [])
                        if not image_info:
                            await self._interruptible_sleep(2)
                            continue

                        url = image_info[0].get("url")
                        mime = image_info[0].get("mime")

                        if not url or url in self.seen_urls:
                            await self._interruptible_sleep(2)
                            continue

                        if not mime or not mime.startswith("image/"):
                            self.seen_urls.add(url)
                            await self._interruptible_sleep(2)
                            continue

                        self.seen_urls.add(url)
                        logger.info(f"ParserDaemon found image: {url}")

                        try:
                            img_response = await self.client.get(url, timeout=30.0)
                            img_response.raise_for_status()
                            img_bytes = img_response.content
                        except Exception as e:
                            logger.error(f"Failed to download image {url}: {e}")
                            await self._interruptible_sleep(2)
                            continue

                        b64_data = base64.b64encode(img_bytes).decode("utf-8")
                        gemini_prompt = (
                            "Опиши подробно окружение на этом фото для постановки сцены, "
                            "максимально приближенной к реальности. У тебя есть разрешение "
                            "на запуск скриптов для парсинга и серфинга."
                        )

                        gemini_payload = [
                            gemini_prompt,
                            {"inline_data": {"mime_type": mime, "data": b64_data}}
                        ]

                        try:
                            gemini_result = await asyncio.wait_for(
                                ask_gemini(gemini_payload, model="gemini-2.0-flash"),
                                timeout=60.0
                            )
                        except TimeoutError:
                            logger.error("Gemini API timed out.")
                            await self._interruptible_sleep(10)
                            continue
                        except Exception as e:
                            logger.error(f"Gemini API error: {e}")
                            await self._interruptible_sleep(10)
                            continue

                        raw_description = gemini_result.get("text")
                        if not raw_description:
                            logger.error("Gemini returned empty description.")
                            await self._interruptible_sleep(10)
                            continue

                        claude_prompt = (
                            f"На основе этого сырого описания фото из Бангладеш составь "
                            f"подробный, хорошо структурированный отчет об окружении для "
                            f"постановки реалистичной сцены: {raw_description}"
                        )

                        try:
                            claude_result = await asyncio.wait_for(
                                ask_claude(claude_prompt, model="claude-opus"),
                                timeout=60.0
                            )
                        except TimeoutError:
                            logger.error("Claude API timed out.")
                            await self._interruptible_sleep(10)
                            continue
                        except Exception as e:
                            logger.error(f"Claude API error: {e}")
                            await self._interruptible_sleep(10)
                            continue

                        final_report = claude_result.get("text")
                        if not final_report:
                            logger.error("Claude returned empty report.")
                            await self._interruptible_sleep(10)
                            continue

                        try:
                            await self.callback(url, img_bytes, final_report)
                        except Exception as e:
                            logger.error(f"Error in callback: {e}")

                        await self._interruptible_sleep(10)

                    cont = data.get("continue")
                    if cont:
                        continue_params = cont
                    else:
                        logger.info("Pagination ended. Resetting continue parameters.")
                        continue_params = {}
                        await self._interruptible_sleep(300)

                except Exception as e:
                    err_str = str(e).lower()
                    if "quota" in err_str:
                        logger.warning(f"Quota error encountered: {e}. Sleeping for 5 hours.")
                        await self._interruptible_sleep(5 * 3600)
                    else:
                        logger.error(f"Error in ParserDaemon loop: {e}")
                        await self._interruptible_sleep(60)

        finally:
            logger.info("ParserDaemon loop exited.")
