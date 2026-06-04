import asyncio
import httpx
import logging
import base64
from typing import Callable, Awaitable
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback: Callable[[str], Awaitable[None]] = None):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None
        self.seen_urls = set()
        self.client = httpx.AsyncClient(
            timeout=30.0,
            headers={"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}
        )

    async def start(self):
        if self._task is None:
            if getattr(self, 'client', None) and self.client.is_closed:
                self.client = httpx.AsyncClient(
                    timeout=30.0,
                    headers={"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}
                )
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_loop())
            if self.send_message_callback:
                try:
                    await self.send_message_callback("🟢 Даемон парсинга запущен.")
                except Exception as e:
                    logger.error(f"Failed to send start message: {e}")
            logger.info("ParserDaemon started.")

    async def stop(self):
        if self._task is not None:
            self._stop_event.set()
            await self._task
            self._task = None
            if not self.client.is_closed:
                await self.client.aclose()
            logger.info("ParserDaemon stopped.")

    async def _run_loop(self):
        continue_params = {}
        try:
            while not self._stop_event.is_set():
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

                try:
                    resp = await self.client.get("https://commons.wikimedia.org/w/api.php", params=params)
                    resp.raise_for_status()
                    data = resp.json()
                except Exception as e:
                    logger.error(f"Error fetching from Wikimedia API: {e}")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=10.0)
                    except asyncio.TimeoutError:
                        pass
                    continue

                if not data:
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=10.0)
                    except asyncio.TimeoutError:
                        pass
                    continue

                if "continue" in data:
                    continue_params = data["continue"]
                else:
                    continue_params = {}

                pages = data.get("query", {}).get("pages", {})
                for page_id, page_info in pages.items():
                    if self._stop_event.is_set():
                        break

                    imageinfo = page_info.get("imageinfo")
                    if not imageinfo:
                        continue

                    url = imageinfo[0].get("url")
                    if not url:
                        continue

                    if url in self.seen_urls:
                        continue

                    ext = url.split('.')[-1].lower()
                    if ext not in ["jpg", "jpeg", "png", "webp"]:
                        self.seen_urls.add(url)
                        continue

                    self.seen_urls.add(url)

                    logger.info(f"Processing image URL: {url}")
                    try:
                        img_resp = await self.client.get(url)
                        img_resp.raise_for_status()
                        b64_data = base64.b64encode(img_resp.content).decode("utf-8")
                        mime_type = f"image/{'jpeg' if ext == 'jpg' else ext}"

                        prompt = (
                            "Опиши подробно это фото из Бангладеш. Опиши окружение для постановки сцены максимально приближенной к реальности. "
                            "У тебя есть permission to run scripts to parse and surf."
                        )

                        payload = [
                            prompt,
                            {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                        ]

                        gemini_resp = await asyncio.wait_for(ask_gemini(payload), timeout=60.0)

                        if gemini_resp.get("status") == "error":
                            error_msg = str(gemini_resp.get("error", "")).lower()
                            if "429" in error_msg or "quota" in error_msg:
                                logger.warning("API Quota exceeded. Sleeping for 5 hours.")
                                try:
                                    await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                                except asyncio.TimeoutError:
                                    pass
                                continue
                            else:
                                logger.error(f"Gemini error: {error_msg}")
                                continue

                        text_content = gemini_resp.get("text", "")
                        if text_content and self.send_message_callback:
                            try:
                                await self.send_message_callback(f"Фото: {url}\n\n{text_content[:3000]}")
                            except Exception as e:
                                logger.error(f"Failed to send result message: {e}")

                    except asyncio.TimeoutError:
                        logger.warning(f"Timeout processing {url}")
                    except Exception as e:
                        logger.error(f"Error processing {url}: {e}")

                if not continue_params:
                    # End of pagination, sleep and reset
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=60.0)
                    except asyncio.TimeoutError:
                        pass

                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=5.0)
                except asyncio.TimeoutError:
                    pass
        except Exception as e:
            logger.error(f"Daemon run loop exception: {e}")
        finally:
            if self.send_message_callback:
                try:
                    await self.send_message_callback("🔴 Даемон парсинга остановлен.")
                except Exception as e:
                    logger.error(f"Failed to send shutdown message: {e}")
