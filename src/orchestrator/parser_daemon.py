import asyncio
import logging
import httpx
from typing import Callable, Optional

from src.worker.vision import process_image_from_bytes
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback: Callable):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task: Optional[asyncio.Task] = None

        # User-Agent для Wikimedia API
        self.headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}

    async def send_message(self, text: str):
        try:
            await self.send_message_callback(text)
        except Exception as e:
            logger.error(f"[ParserDaemon] Ошибка отправки сообщения: {e}")

    def start(self):
        """Запуск демона."""
        if self._task and not self._task.done():
            logger.info("Daemon is already running.")
            return False

        self._stop_event.clear()
        self._task = asyncio.create_task(self._loop())
        logger.info("Daemon started.")
        return True

    def stop(self):
        """Остановка демона."""
        self._stop_event.set()
        logger.info("Daemon stopping...")
        if self._task:
            self._task.cancel()
        return True

    async def _fetch_wikimedia_images(self, offset: int = 0) -> dict:
        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": "Bangladesh",
            "gsrnamespace": "6",
            "gsrlimit": "10",
            "gsroffset": str(offset),
            "prop": "imageinfo",
            "iiprop": "url|mime",
        }

        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(url, params=params, headers=self.headers)
            resp.raise_for_status()
            return resp.json()

    async def _process_image(self, title: str, url: str) -> bool:
        # Проверяем расширение
        ext = url.split('.')[-1].lower()
        if ext not in ["jpg", "jpeg", "png", "webp"]:
            logger.info(f"Skipping non-image file {title}: {url}")
            return False

        try:
            # Скачиваем изображение
            async with httpx.AsyncClient(timeout=60.0) as client:
                resp = await client.get(url, headers=self.headers)
                resp.raise_for_status()
                image_bytes = resp.content

            # Шаг 1: Gemini OCR/Vision
            prompt_vision = "Опиши подробно, что изображено на этом фото из Бангладеш."
            vision_result = await process_image_from_bytes(image_bytes, filename=title, prompt=prompt_vision)

            if vision_result["status"] != "ok":
                logger.error(f"Gemini error: {vision_result.get('error')}")
                return False

            gemini_description = vision_result["text"]

            # Шаг 2: Claude Analysis
            prompt_claude = (
                "Тебе дано разрешение на запуск скриптов...\n"
                "Ниже приведено описание фотографии из Бангладеш.\n"
                "Опиши окружение для постановки сцены из Бангладеш максимально приближенной к реальности.\n\n"
                f"Описание: {gemini_description}\n"
                f"Оригинал: {url}"
            )

            claude_result = await ask_claude(prompt_claude)

            if claude_result["status"] != "ok":
                logger.error(f"Claude error: {claude_result.get('error')}")
                return False

            final_text = f"**{title}**\n\n{claude_result['text']}\n\n[Оригинал]({url})"
            await self.send_message(final_text)
            return True

        except Exception as e:
            logger.error(f"Ошибка при обработке изображения {url}: {e}")
            return False

    async def _loop(self):
        try:
            await self.send_message("🟢 Демон парсинга Бангладеш запущен.")
            offset = 0
            while not self._stop_event.is_set():
                try:
                    data = await asyncio.wait_for(self._fetch_wikimedia_images(offset), timeout=300)

                    if "query" not in data or "pages" not in data["query"]:
                        logger.info("Нет больше результатов.")
                        await self.send_message("Завершен парсинг (нет больше результатов). Сплю 5 часов...")
                        await asyncio.sleep(5 * 3600)
                        offset = 0
                        continue

                    pages = data["query"]["pages"]
                    for page_id, page_info in pages.items():
                        if self._stop_event.is_set():
                            break

                        title = page_info.get("title", "Image")
                        image_info = page_info.get("imageinfo", [{}])[0]
                        url = image_info.get("url")

                        if url:
                            # Обработка с тайм-аутом, чтобы предотвратить зависание
                            await asyncio.wait_for(self._process_image(title, url), timeout=300)

                    # Пагинация
                    if "continue" in data and "gsroffset" in data["continue"]:
                        offset = data["continue"]["gsroffset"]
                    else:
                        logger.info("Достигнут конец результатов.")
                        await self.send_message("Завершен парсинг (достигнут конец результатов). Сплю 5 часов...")
                        await asyncio.sleep(5 * 3600)
                        offset = 0
                        continue

                except asyncio.TimeoutError:
                    logger.warning("Тайм-аут запроса/обработки. Продолжаем...")
                except Exception as e:
                    logger.error(f"Ошибка в цикле демона: {e}")
                    await self.send_message(f"Критическая ошибка демона (сплю 5 часов): {e}")
                    await asyncio.sleep(5 * 3600)
                    offset = 0

        except asyncio.CancelledError:
            logger.info("Daemon cancelled.")
        finally:
            await self.send_message("🔴 Демон парсинга остановлен.")
