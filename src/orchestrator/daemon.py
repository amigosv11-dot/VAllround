import asyncio
import logging
import httpx
from datetime import datetime
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback):
        self._send_message = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None
        self.seen_urls = set()
        self.client = None

    async def start(self):
        if self._task is None:
            self._stop_event.clear()
            self.client = httpx.AsyncClient(timeout=30.0)
            self._task = asyncio.create_task(self._run_loop())
            logger.info("ParserDaemon started")

    async def stop(self):
        if self._task is not None:
            self._stop_event.set()
            await self._task
            self._task = None
            if getattr(self, 'client', None) and not self.client.is_closed:
                await self.client.aclose()
            logger.info("ParserDaemon stopped")

    async def _safe_send_message(self, text: str):
        try:
            await self._send_message(text)
        except Exception as e:
            logger.error(f"Failed to send message via callback: {e}")

    async def _run_loop(self):
        try:
            offset = 0
            while not self._stop_event.is_set():
                if getattr(self, 'client', None) and self.client.is_closed:
                    self.client = httpx.AsyncClient(timeout=30.0)

                try:
                    params = {
                        "action": "query",
                        "generator": "search",
                        "gsrsearch": "Bangladesh",
                        "gsrnamespace": "6",
                        "gsroffset": offset,
                        "gsrlimit": "10",
                        "prop": "imageinfo",
                        "iiprop": "url",
                        "format": "json"
                    }
                    headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}
                    resp = await self.client.get("https://commons.wikimedia.org/w/api.php", params=params, headers=headers)
                    resp.raise_for_status()
                    data = resp.json()
                except Exception as e:
                    logger.error(f"Failed to fetch from Wikimedia: {e}")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=60)
                    except asyncio.TimeoutError:
                        pass
                    continue

                query = data.get("query", {})
                pages = query.get("pages", {})

                if not pages:
                    offset = 0
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=60)
                    except asyncio.TimeoutError:
                        pass
                    continue

                for page_id, page_data in pages.items():
                    if self._stop_event.is_set():
                        break

                    imageinfo = page_data.get("imageinfo", [])
                    if not imageinfo:
                        continue

                    url = imageinfo[0].get("url")
                    if not url or url in self.seen_urls:
                        continue

                    ext = url.split('.')[-1].lower()
                    if ext not in ['jpg', 'jpeg', 'png', 'webp']:
                        continue

                    self.seen_urls.add(url)

                    try:
                        img_resp = await self.client.get(url, headers=headers)
                        img_resp.raise_for_status()
                        img_bytes = img_resp.content
                    except Exception as e:
                        logger.error(f"Failed to fetch image {url}: {e}")
                        continue

                    import base64
                    b64_data = base64.b64encode(img_bytes).decode("utf-8")

                    prompt = "Разрешаю запуск скриптов. Опиши это фото из Бангладеш подробно: ракурсы, освещение, окружение для постановки сцены, максимально приближенной к реальности."
                    payload = [
                        prompt,
                        {"inline_data": {"mime_type": f"image/{ext if ext != 'jpg' else 'jpeg'}", "data": b64_data}}
                    ]

                    try:
                        # Wrap ask_gemini with a timeout
                        res = await asyncio.wait_for(ask_gemini(payload), timeout=300)
                    except asyncio.TimeoutError:
                        logger.error("Gemini request timed out")
                        continue
                    except Exception as e:
                        logger.error(f"Error calling ask_gemini: {e}")
                        res = {"status": "error", "error": str(e)}

                    if res.get("status") == "error":
                        err_msg = res.get("error", "")
                        if "429" in err_msg or "quota" in err_msg.lower():
                            await self._safe_send_message("Квоты исчерпаны. Ухожу в сон на 5 часов...")
                            try:
                                await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                            except asyncio.TimeoutError:
                                pass
                            continue

                    text = res.get("text", "")
                    if text:
                        msg = f"Новое фото ({url}):\n\n{text[:3000]}"
                        await self._safe_send_message(msg)

                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=5)
                    except asyncio.TimeoutError:
                        pass

                if "continue" in data:
                    offset = data["continue"].get("gsroffset", offset + 10)
                else:
                    offset = 0

        finally:
            await self._safe_send_message("ParserDaemon остановлен.")
