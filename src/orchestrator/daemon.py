import asyncio
import logging
import httpx
import base64
from typing import Callable, Any
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self):
        self.seen_urls = set()
        self._stop_event = asyncio.Event()
        self._task = None
        self.client = None
        self.send_message_callback = None

    def start(self, send_message_callback: Callable[[str], Any]):
        if self._task is None:
            self._stop_event.clear()
            self.send_message_callback = send_message_callback

            if not getattr(self, 'client', None) or self.client.is_closed:
                self.client = httpx.AsyncClient(
                    headers={"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"},
                    timeout=30.0
                )

            self._task = asyncio.create_task(self._loop())
            logger.info("[DAEMON] ParserDaemon started.")

    async def stop(self):
        self._stop_event.set()
        if self._task:
            await self._task
            self._task = None

        if getattr(self, 'client', None) and not self.client.is_closed:
            await self.client.aclose()
        logger.info("[DAEMON] ParserDaemon stopped.")

    async def _safe_send(self, text: str):
        if self.send_message_callback:
            try:
                await self.send_message_callback(text)
            except Exception as e:
                logger.error(f"[DAEMON] Error sending message: {e}")

    async def _loop(self):
        try:
            gsroffset = 0
            while not self._stop_event.is_set():
                try:
                    url = "https://commons.wikimedia.org/w/api.php"
                    params = {
                        "action": "query",
                        "generator": "search",
                        "gsrsearch": "Bangladesh",
                        "gsrnamespace": "6",
                        "prop": "imageinfo",
                        "iiprop": "url",
                        "format": "json",
                        "gsroffset": gsroffset
                    }

                    response = await self.client.get(url, params=params)
                    if response.status_code == 429:
                        logger.warning("[DAEMON] Wikimedia API quota exhausted. Sleeping 5 hours.")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=18000)
                        except asyncio.TimeoutError:
                            pass
                        continue

                    data = response.json()

                    if "continue" in data and "gsroffset" in data["continue"]:
                        gsroffset = data["continue"]["gsroffset"]
                    else:
                        gsroffset = 0 # reset pagination if exhausted

                    pages = data.get("query", {}).get("pages", {})
                    if not pages:
                        await asyncio.sleep(60)
                        continue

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

                        ext = image_url.split(".")[-1].lower()
                        if ext not in ["jpg", "jpeg", "png", "webp"]:
                            continue

                        logger.info(f"[DAEMON] Processing image: {image_url}")

                        # Download image
                        img_response = await self.client.get(image_url)
                        if img_response.status_code != 200:
                            logger.error(f"[DAEMON] Failed to download {image_url}")
                            continue

                        b64_data = base64.b64encode(img_response.content).decode("utf-8")
                        mime_type = f"image/{ext}" if ext != "jpg" else "image/jpeg"

                        question = [
                            {"text": "Ты агент. Подробно опиши это фото из Бангладеш с разных ракурсов для постановки сцены максимально приближенной к реальности. Разрешаю запуск скриптов."},
                            {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                        ]

                        try:
                            gemini_resp = await asyncio.wait_for(ask_gemini(question), timeout=300)
                        except asyncio.TimeoutError:
                            logger.error("[DAEMON] Gemini timeout.")
                            continue

                        status = gemini_resp.get("status")
                        if status == "error":
                            err_str = str(gemini_resp.get("error", "")).lower()
                            if "quota" in err_str or "429" in err_str:
                                logger.warning("[DAEMON] Gemini quota exhausted. Sleeping 5 hours.")
                                try:
                                    await asyncio.wait_for(self._stop_event.wait(), timeout=18000)
                                except asyncio.TimeoutError:
                                    pass
                                break
                            else:
                                logger.error(f"[DAEMON] Gemini error: {err_str}")
                        elif status == "ok":
                            text = gemini_resp.get("text", "")
                            msg = f"📸 Описание фото: {image_url}\n\n{text[:4000]}"
                            await self._safe_send(msg)

                        # Small delay between processing
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=10)
                        except asyncio.TimeoutError:
                            pass

                except Exception as e:
                    logger.error(f"[DAEMON] Loop error: {e}")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=60)
                    except asyncio.TimeoutError:
                        pass

        finally:
            await self._safe_send("🔴 Парсинг остановлен.")
