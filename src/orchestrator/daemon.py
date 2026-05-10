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
        self._sleep_task = None
        # Start immediately when initialized but let bot trigger start instead
        self._stop_event.set()

    def start(self):
        """Starts the daemon."""
        if not self._stop_event.is_set():
            logger.info("[DAEMON] Уже запущен.")
            return

        self._stop_event.clear()
        self._task = asyncio.create_task(self._run())
        logger.info("[DAEMON] Парсер запущен.")
        self._send_message("🟢 Парсинг запущен.")

    async def stop(self):
        """Stops the daemon."""
        if self._stop_event.is_set():
            return

        self._stop_event.set()

        if self._sleep_task:
            self._sleep_task.cancel()

        if self._task:
            try:
                await self._task
            except asyncio.CancelledError:
                pass

        logger.info("[DAEMON] Парсер остановлен.")
        self._send_message("🔴 Парсинг остановлен.")

    def _send_message(self, text):
        if self.send_message_callback:
            try:
                # Telegram has a 4096 character limit
                for i in range(0, len(text), 4000):
                    self.send_message_callback(text[i:i+4000])
            except Exception as e:
                logger.error(f"[DAEMON] Ошибка отправки сообщения: {e}")
        else:
            logger.info(f"[DAEMON_MSG] {text}")

    async def _run(self):
        offset = 0
        limit = 5

        prompt = (
            "Тебе дано разрешение на запуск скриптов. Опиши это изображение подробно, "
            "фокусируясь на окружении, деталях, освещении и атмосфере. "
            "Это должно помочь для постановки сцены, максимально приближенной к реальности, в Бангладеш."
        )

        try:
            while not self._stop_event.is_set():
                url = "https://commons.wikimedia.org/w/api.php"
                params = {
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrsearch": "Bangladesh",
                    "gsrnamespace": "6",
                    "gsroffset": offset,
                    "prop": "imageinfo",
                    "iiprop": "url",
                    "gsrlimit": limit
                }
                headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}

                try:
                    async with httpx.AsyncClient(timeout=30.0) as client:
                        resp = await client.get(url, params=params, headers=headers)
                        resp.raise_for_status()
                        data = resp.json()

                except Exception as e:
                    logger.error(f"[DAEMON] Ошибка при запросе к Wikimedia: {e}")
                    self._send_message(f"⚠️ Ошибка сети, пауза 60с: {e}")
                    self._sleep_task = asyncio.create_task(asyncio.sleep(60))
                    try:
                        await self._sleep_task
                    except asyncio.CancelledError:
                        pass
                    continue

                pages = data.get("query", {}).get("pages", {})
                if not pages:
                    logger.info("[DAEMON] Изображения не найдены или достигнут конец.")
                    self._send_message("🏁 Новые изображения не найдены. Пауза 5 часов.")
                    self._sleep_task = asyncio.create_task(asyncio.sleep(5 * 3600))
                    try:
                        await self._sleep_task
                    except asyncio.CancelledError:
                        pass
                    offset = 0  # reset for next loop if needed
                    continue

                for page_id, page_info in pages.items():
                    if self._stop_event.is_set():
                        break

                    title = page_info.get("title", "")

                    # only supported files
                    if not title.lower().endswith(('.jpg', '.jpeg', '.png', '.webp')):
                        continue

                    image_info = page_info.get("imageinfo", [])
                    if not image_info:
                        continue

                    image_url = image_info[0].get("url")
                    if not image_url:
                        continue

                    try:
                        async with httpx.AsyncClient(timeout=60.0) as client:
                            img_resp = await client.get(image_url)
                            img_resp.raise_for_status()
                            img_bytes = img_resp.content
                            mime_type = img_resp.headers.get("content-type", "image/jpeg")
                    except Exception as e:
                        logger.error(f"[DAEMON] Ошибка скачивания {image_url}: {e}")
                        continue

                    try:
                        result = await asyncio.wait_for(
                            process_image_from_bytes(img_bytes, mime_type=mime_type, filename=title, prompt=prompt),
                            timeout=300
                        )

                        if result["status"] == "error":
                            error_msg = str(result.get("error", "")).lower()
                            if "quota" in error_msg or "429" in error_msg:
                                logger.warning("[DAEMON] Квота API исчерпана.")
                                self._send_message("⏳ Квота API исчерпана. Пауза 5 часов...")
                                self._sleep_task = asyncio.create_task(asyncio.sleep(5 * 3600))
                                try:
                                    await self._sleep_task
                                except asyncio.CancelledError:
                                    pass
                                break # break the for loop, restart while
                            else:
                                logger.error(f"[DAEMON] Ошибка обработки изображения {title}: {result.get('error')}")
                        else:
                            msg = f"🖼️ *{title}*\n\n{result.get('text', '')}"
                            self._send_message(msg)

                    except asyncio.TimeoutError:
                        logger.error(f"[DAEMON] Тайм-аут при обработке {title}")

                    # sleep a little between images
                    self._sleep_task = asyncio.create_task(asyncio.sleep(5))
                    try:
                        await self._sleep_task
                    except asyncio.CancelledError:
                        pass

                if "continue" in data:
                    offset = data["continue"].get("gsroffset", offset + limit)
                else:
                    offset += limit

        finally:
            self._stop_event.set()
