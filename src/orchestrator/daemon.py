import asyncio
import logging
import httpx
import base64
from typing import Callable, Awaitable, Any

from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_cb: Callable[[str], Awaitable[Any]], send_photo_cb: Callable[[str, bytes], Awaitable[Any]]):
        self.send_message_cb = send_message_cb
        self.send_photo_cb = send_photo_cb
        self.seen_urls = set()
        self._stop_event = asyncio.Event()
        self._task = None
        self.client = None

    async def start(self):
        if self._task is None:
            self._stop_event.clear()
            self.client = httpx.AsyncClient(timeout=30.0, headers={'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'})
            self._task = asyncio.create_task(self._loop())

    async def stop(self):
        self._stop_event.set()
        if self._task:
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        if getattr(self, 'client', None) and not self.client.is_closed:
            await self.client.aclose()

    async def _handle_quota_exhaustion(self, msg: str):
        logger.warning(f"Quota exhausted: {msg}. Sleeping for 5 hours.")
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
        except asyncio.TimeoutError:
            pass

    async def _loop(self):
        try:
            continue_params = {}
            while not self._stop_event.is_set():
                url = "https://commons.wikimedia.org/w/api.php"
                params = {
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": "Bangladesh",
                    "gsrnamespace": "6",
                    "prop": "imageinfo",
                    "iiprop": "url",
                    "format": "json"
                }
                params.update(continue_params)

                try:
                    resp = await self.client.get(url, params=params, timeout=30.0)
                    if resp.status_code == 429:
                        await self._handle_quota_exhaustion("HTTP 429 from Wikimedia")
                        continue

                    resp.raise_for_status()
                    data = resp.json()

                    if not data:
                        logger.warning("Empty data received")
                        continue

                    pages = data.get("query", {}).get("pages", {})
                    for page_id, page_data in pages.items():
                        if self._stop_event.is_set():
                            break

                        imageinfo = page_data.get("imageinfo", [])
                        if not imageinfo:
                            continue

                        image_url = imageinfo[0].get("url")
                        if not image_url or image_url in self.seen_urls:
                            continue

                        self.seen_urls.add(image_url)
                        logger.info(f"Processing image: {image_url}")

                        try:
                            # Download image
                            img_resp = await self.client.get(image_url, timeout=30.0)
                            if img_resp.status_code == 429:
                                await self._handle_quota_exhaustion("HTTP 429 on image download")
                                break
                            img_resp.raise_for_status()
                            img_bytes = img_resp.content
                            b64_data = base64.b64encode(img_bytes).decode("utf-8")

                            # Ask Gemini
                            gemini_prompt = "Analyze this image of Bangladesh in extreme detail focusing on environment, lighting, and angles to set a highly realistic scene."
                            try:
                                gemini_res = await asyncio.wait_for(
                                    ask_gemini(
                                        question=[
                                            gemini_prompt,
                                            {"inline_data": {"mime_type": "image/jpeg", "data": b64_data}}
                                        ]
                                    ),
                                    timeout=60.0
                                )
                            except asyncio.TimeoutError:
                                logger.error("Gemini request timed out")
                                continue

                            gemini_text = gemini_res.get("text", "")
                            if gemini_res.get("status") == "error":
                                err = gemini_res.get("error", "")
                                if "quota" in err.lower() or "429" in err:
                                    await self._handle_quota_exhaustion(err)
                                    break
                                continue

                            if not gemini_text:
                                continue

                            # Ask Claude
                            claude_prompt = f"Based on this description, finalize a well-structured report:\n\n{gemini_text}"
                            try:
                                claude_res = await asyncio.wait_for(
                                    ask_claude(question=claude_prompt),
                                    timeout=60.0
                                )
                            except asyncio.TimeoutError:
                                logger.error("Claude request timed out")
                                continue

                            claude_text = claude_res.get("text", "")
                            if claude_res.get("status") == "error":
                                err = claude_res.get("error", "")
                                if "quota" in err.lower() or "429" in err:
                                    await self._handle_quota_exhaustion(err)
                                    break
                                continue

                            if not claude_text:
                                continue

                            # Send to Telegram
                            if self.send_photo_cb:
                                await self.send_photo_cb(caption="Original Image", photo=img_bytes)
                            if self.send_message_cb:
                                try:
                                    await self.send_message_cb(text=claude_text, parse_mode="Markdown")
                                except Exception as e:
                                    logger.warning(f"Failed to send Markdown, retrying plain text: {e}")
                                    await self.send_message_cb(text=claude_text, parse_mode=None)

                        except Exception as e:
                            logger.error(f"Error processing {image_url}: {e}")

                        # Delay between images
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=10.0)
                        except asyncio.TimeoutError:
                            pass

                    # Pagination
                    cont = data.get("continue")
                    if cont:
                        continue_params = cont
                    else:
                        continue_params = {}
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=60.0)
                        except asyncio.TimeoutError:
                            pass

                except Exception as e:
                    logger.error(f"Error fetching Wikimedia API: {e}")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=60.0)
                    except asyncio.TimeoutError:
                        pass
        finally:
            if self.send_message_cb:
                try:
                    await self.send_message_cb(text="🛑 Парсинг остановлен.", parse_mode=None)
                except Exception:
                    pass
