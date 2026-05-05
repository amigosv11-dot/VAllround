import asyncio
import logging
import httpx
from src.worker.vision import process_image_from_bytes

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None

        self.wikimedia_api_url = "https://commons.wikimedia.org/w/api.php"
        self.user_agent = "VAllroundBot/1.0 (contact@vallround.com)"
        self.gsroffset = 0

        self.prompt = (
            "Тебе дано разрешение на запуск скриптов... "
            "Внимательно изучи это фото из Бангладеш. "
            "Подробно опиши окружение, ракурс, освещение, детали объектов, текстуры "
            "и общую атмосферу для постановки сцены, максимально приближенной к реальности."
        )

    def start(self):
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run())
            self._safe_send_message("🟢 ParserDaemon запущен.")

    def stop(self):
        self._stop_event.set()
        if self._task:
            self._task.cancel()
        self._safe_send_message("🔴 ParserDaemon остановлен.")

    def _safe_send_message(self, text: str):
        try:
            # Telegram message limit is 4096. Chunk messages if necessary.
            for i in range(0, len(text), 4000):
                self.send_message_callback(text[i:i+4000])
        except Exception as e:
            logger.error(f"[Daemon] Ошибка отправки сообщения в Telegram: {e}")

    async def _run(self):
        while not self._stop_event.is_set():
            try:
                # 1. Fetch image metadata from Wikimedia Commons
                headers = {"User-Agent": self.user_agent}
                params = {
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrsearch": "Bangladesh",
                    "gsrnamespace": "6", # File namespace
                    "gsrlimit": "1",
                    "gsroffset": self.gsroffset,
                    "prop": "imageinfo",
                    "iiprop": "url",
                }

                async with httpx.AsyncClient() as client:
                    resp = await client.get(self.wikimedia_api_url, params=params, headers=headers)
                    resp.raise_for_status()
                    data = resp.json()

                if "query" not in data or "pages" not in data["query"]:
                    self._safe_send_message("⚠️ ParserDaemon: Нет больше результатов или ошибка API Commons. Сплю 5 часов.")
                    await asyncio.sleep(5 * 3600)
                    self.gsroffset = 0
                    continue

                pages = data["query"]["pages"]
                page = next(iter(pages.values()))
                image_url = page["imageinfo"][0]["url"]

                # Increment offset for next cycle
                self.gsroffset += 1

                valid_exts = ('.jpg', '.jpeg', '.png', '.webp')
                if not image_url.lower().endswith(valid_exts):
                    logger.info(f"[Daemon] Skipped non-image file: {image_url}")
                    continue

                # 2. Download the image
                async with httpx.AsyncClient() as client:
                    img_resp = await client.get(image_url, headers=headers)
                    img_resp.raise_for_status()
                    image_bytes = img_resp.content

                # 3. Process image with Gemini Flash Vision
                try:
                    result = await asyncio.wait_for(
                        process_image_from_bytes(image_bytes, self.prompt),
                        timeout=300
                    )
                except asyncio.TimeoutError:
                    self._safe_send_message(f"⚠️ ParserDaemon: Таймаут (300с) при обработке: {image_url}")
                    await asyncio.sleep(10)
                    continue

                if result["status"] == "error":
                    error_msg = result.get("error", "Unknown error")
                    if "429" in error_msg or "quota" in error_msg.lower():
                        self._safe_send_message("⚠️ ParserDaemon: Исчерпаны квоты API. Сплю 5 часов.")
                        await asyncio.sleep(5 * 3600)
                        continue
                    else:
                        self._safe_send_message(f"⚠️ ParserDaemon: Ошибка обработки {image_url}: {error_msg}")
                        await asyncio.sleep(60)
                        continue

                description = result["text"]
                msg = f"📸 **Новое фото (Бангладеш):**\n{image_url}\n\n📝 **Описание для сцены:**\n{description}"
                self._safe_send_message(msg)

                # Wait before next request to avoid overwhelming services
                await asyncio.sleep(30)

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"[Daemon] Цикл прерван ошибкой: {e}")
                self._safe_send_message(f"⚠️ ParserDaemon столкнулся с ошибкой: {e}. Перезапуск цикла через 60 сек.")
                await asyncio.sleep(60)
