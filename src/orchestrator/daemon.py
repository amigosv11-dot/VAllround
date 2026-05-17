import asyncio
import logging
import httpx
from src.worker.vision import process_image_from_bytes

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback=None):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None
        self.seen_urls = set()
        self.client = None

    async def _safe_send(self, text: str):
        if self.send_message_callback:
            try:
                await self.send_message_callback(text)
            except Exception as e:
                logger.error(f"[DAEMON] Failed to send message: {e}")

    async def _loop(self):
        await self._safe_send("🟢 Демон парсинга Бангладеш запущен. Ищу фото...")

        # Start at offset 0
        offset = 0

        try:
            while not self._stop_event.is_set():
                if getattr(self, 'client', None) is None or self.client.is_closed:
                    self.client = httpx.AsyncClient(timeout=30.0)

                try:
                    # Query Wikimedia Commons for Bangladesh photos
                    params = {
                        "action": "query",
                        "generator": "search",
                        "gsrsearch": "Bangladesh",
                        "gsrnamespace": "6",
                        "prop": "imageinfo",
                        "iiprop": "url",
                        "format": "json",
                        "gsroffset": offset,
                        "gsrlimit": 10
                    }
                    headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}

                    resp = await self.client.get("https://commons.wikimedia.org/w/api.php", params=params, headers=headers)
                    resp.raise_for_status()
                    data = resp.json()

                    pages = data.get("query", {}).get("pages", {})
                    if not pages:
                        await self._safe_send("⚠️ Нет результатов. Перерыв 10 мин.")
                        await asyncio.sleep(600)
                        continue

                    offset = data.get("continue", {}).get("gsroffset", offset + 10)

                    for page_id, page_data in pages.items():
                        if self._stop_event.is_set():
                            break

                        title = page_data.get("title", "")
                        imageinfo = page_data.get("imageinfo", [])
                        if not imageinfo:
                            continue

                        img_url = imageinfo[0].get("url")
                        if not img_url or img_url in self.seen_urls:
                            continue

                        self.seen_urls.add(img_url)

                        # Validate file extension
                        ext = title.lower().split('.')[-1]
                        if ext not in ['jpg', 'jpeg', 'png', 'webp']:
                            continue

                        await self._safe_send(f"📸 Обрабатываю: {title}")

                        # Fetch image
                        img_resp = await self.client.get(img_url)
                        img_resp.raise_for_status()
                        img_bytes = img_resp.content

                        # Query Gemini
                        prompt = (
                            "Опиши подробно это фото из Бангладеш для постановки сцены "
                            "максимально приближенной к реальности. Опиши освещение, "
                            "окружение, цвета, атмосферу и мелкие детали."
                        )

                        try:
                            # Wrap in wait_for to prevent hanging
                            res = await asyncio.wait_for(
                                process_image_from_bytes(img_bytes, filename=title, prompt=prompt),
                                timeout=300
                            )
                        except asyncio.TimeoutError:
                            logger.error(f"[DAEMON] Timeout on {title}")
                            continue

                        status = res.get("status")
                        text = res.get("text", "")

                        # Handle quota limits
                        if status == "error" and ("429" in res.get("error", "") or "quota" in res.get("error", "").lower()):
                            await self._safe_send("🛑 Квота API исчерпана. Сон 5 часов.")
                            try:
                                await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                            except asyncio.TimeoutError:
                                pass
                            continue

                        if status == "ok" and text:
                            await self._safe_send(f"📝 Описание:\n{text[:1000]}")

                        # Sleep between images
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=10)
                        except asyncio.TimeoutError:
                            pass

                except Exception as e:
                    logger.error(f"[DAEMON] Внутренняя ошибка цикла: {e}")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=60)
                    except asyncio.TimeoutError:
                        pass

        finally:
            if getattr(self, 'client', None) and not self.client.is_closed:
                await self.client.aclose()
            await self._safe_send("🔴 Демон остановлен.")
            self._task = None

    def start(self):
        if self._task is None:
            self._stop_event.clear()
            self._task = asyncio.create_task(self._loop())

    def stop(self):
        self._stop_event.set()
