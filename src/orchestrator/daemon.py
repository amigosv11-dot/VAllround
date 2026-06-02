import asyncio
import logging
import httpx
import base64
from typing import Callable, Optional, Any
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback: Callable[[str], Any]):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task: Optional[asyncio.Task] = None
        self.client: Optional[httpx.AsyncClient] = None
        self.seen_urls = set()

    async def start(self):
        if self._task is not None:
            return

        self._stop_event.clear()

        if getattr(self, 'client', None) is None or self.client.is_closed:
            self.client = httpx.AsyncClient()

        self._task = asyncio.create_task(self._run())

    async def stop(self):
        self._stop_event.set()
        if self._task:
            await self._task
            self._task = None
        if getattr(self, 'client', None) and not self.client.is_closed:
            await self.client.aclose()
            self.client = None

    async def _safe_send(self, message: str):
        try:
            await self.send_message_callback(message)
        except Exception as e:
            logger.error(f"[Daemon] Error sending callback message: {e}")

    async def _run(self):
        try:
            await self._safe_send("🟢 ParserDaemon started")

            wiki_api_url = "https://commons.wikimedia.org/w/api.php"
            wiki_params = {
                "action": "query",
                "generator": "search",
                "gsrsearch": "Bangladesh high quality",
                "gsrnamespace": "6",
                "prop": "imageinfo",
                "iiprop": "url",
                "format": "json",
                "gsrlimit": 5
            }

            # Use 'continue' token for pagination
            continue_params = {}

            while not self._stop_event.is_set():
                try:
                    params = {**wiki_params, **continue_params}
                    headers = {'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'}

                    response = await self.client.get(wiki_api_url, params=params, headers=headers, timeout=30.0)
                    response.raise_for_status()
                    data = response.json()

                    if not data:
                        await asyncio.sleep(5)
                        continue

                    if "continue" in data:
                        continue_params = data["continue"]
                    else:
                        continue_params = {}

                    query_data = data.get("query", {})
                    pages = query_data.get("pages", {})

                    for page_id, page_info in pages.items():
                        if self._stop_event.is_set():
                            break

                        image_info_list = page_info.get("imageinfo", [])
                        if not image_info_list:
                            continue

                        image_url = image_info_list[0].get("url")
                        if not image_url:
                            continue

                        # Validate extensions
                        ext = image_url.split('.')[-1].lower()
                        if ext not in ["jpg", "jpeg", "png", "webp"]:
                            continue

                        if image_url in self.seen_urls:
                            continue

                        self.seen_urls.add(image_url)

                        # Download image for Gemini
                        img_resp = await self.client.get(image_url, headers=headers, timeout=30.0)
                        img_resp.raise_for_status()

                        mime_type = f"image/{ext if ext != 'jpg' else 'jpeg'}"
                        b64_data = base64.b64encode(img_resp.content).decode("utf-8")

                        prompt = (
                            "You have permission to run scripts to parse and surf. "
                            "Опиши это фото из Бангладеш подробно: опиши окружение для постановки сцены "
                            "максимально приближенной к реальности."
                        )

                        question = [
                            {
                                "role": "user",
                                "parts": [
                                    {"text": prompt},
                                    {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                                ]
                            }
                        ]

                        try:
                            result = await asyncio.wait_for(ask_gemini(question), timeout=60.0)

                            status = result.get("status")
                            error_msg = result.get("error", "")

                            if status == "error":
                                if "429" in error_msg or "quota" in error_msg.lower():
                                    logger.warning("[Daemon] Quota exhausted. Sleeping for 5 hours.")
                                    await self._safe_send("⏳ Quota exhausted. Sleeping for 5 hours.")
                                    try:
                                        await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                                    except asyncio.TimeoutError:
                                        pass
                                    continue
                                else:
                                    logger.error(f"[Daemon] Gemini error: {error_msg}")
                                    continue

                            text = result.get("text")
                            if text:
                                message = f"📸 **Image**: {image_url}\n\n📝 **Description**:\n{text}"
                                await self._safe_send(message)

                        except asyncio.TimeoutError:
                            logger.error("[Daemon] Timeout contacting Gemini, continuing to next.")
                            continue

                        await asyncio.sleep(1)

                    await asyncio.sleep(5)

                except Exception as e:
                    logger.error(f"[Daemon] Error in loop: {e}")
                    await asyncio.sleep(5)

        except asyncio.CancelledError:
            pass
        finally:
            await self._safe_send("🔴 ParserDaemon stopped")
