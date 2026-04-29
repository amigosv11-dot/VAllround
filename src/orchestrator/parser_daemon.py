import asyncio
import logging
import httpx
from typing import Callable, Awaitable
from src.worker.vision import process_image_from_bytes

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message: Callable[[int, str], Awaitable[None]], chat_id: int):
        self.send_message = send_message
        self.chat_id = chat_id
        self._stop_event = asyncio.Event()
        self._task = None
        self.offset = 0

    async def _send_chunked(self, text: str):
        """Разбивает длинный текст на чанки по 4000 символов и отправляет."""
        chunk_size = 4000
        for i in range(0, len(text), chunk_size):
            chunk = text[i:i+chunk_size]
            try:
                await self.send_message(self.chat_id, chunk)
            except Exception as e:
                logger.error(f"[DAEMON] Ошибка отправки сообщения: {e}")

    async def start(self):
        """Запуск цикла демона."""
        if self._task and not self._task.done():
            logger.info("[DAEMON] Демон уже запущен.")
            return

        self._stop_event.clear()
        self._task = asyncio.create_task(self._run_loop())
        await self._send_chunked("🟢 Парсер запущен. Начинаю сбор фото Бангладеш...")

    async def stop(self):
        """Остановка цикла демона."""
        self._stop_event.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        await self._send_chunked("🔴 Парсер остановлен.")

    async def _run_loop(self):
        headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}
        prompt = "Тебе дано разрешение на запуск скриптов... Опиши подробно окружение на этом фото из Бангладеш для постановки сцены, максимально приближенной к реальности, с разных ракурсов."

        while not self._stop_event.is_set():
            try:
                async with httpx.AsyncClient(timeout=30.0) as client:
                    # Поиск фото в Wikimedia Commons
                    url = "https://commons.wikimedia.org/w/api.php"
                    params = {
                        "action": "query",
                        "prop": "imageinfo",
                        "iiprop": "url|mime",
                        "generator": "search",
                        "gsrsearch": "Bangladesh",
                        "gsrnamespace": 6,
                        "format": "json",
                        "gsroffset": self.offset,
                        "gsrlimit": 1
                    }

                    resp = await client.get(url, params=params, headers=headers)
                    if resp.status_code != 200:
                        logger.error(f"[DAEMON] Ошибка API Wikimedia: {resp.status_code}")
                        await asyncio.sleep(60)
                        continue

                    data = resp.json()
                    pages = data.get("query", {}).get("pages", {})

                    if not pages:
                        logger.info("[DAEMON] Нет новых фото. Начинаю с начала.")
                        self.offset = 0
                        await asyncio.sleep(60)
                        continue

                    # Пагинация
                    self.offset = data.get("continue", {}).get("gsroffset", self.offset + 1)

                    for page_id, page_data in pages.items():
                        imageinfo = page_data.get("imageinfo", [{}])[0]
                        image_url = imageinfo.get("url")
                        mime_type = imageinfo.get("mime", "image/jpeg")

                        if not image_url:
                            continue

                        # Скачиваем изображение
                        img_resp = await client.get(image_url, headers=headers)
                        if img_resp.status_code != 200:
                            logger.error(f"[DAEMON] Ошибка скачивания фото: {img_resp.status_code}")
                            continue

                        image_bytes = img_resp.content

                        # Передаем в Vision (Gemini Flash)
                        try:
                            # Оборачиваем в timeout для защиты от зависаний
                            vision_resp = await asyncio.wait_for(
                                process_image_from_bytes(image_bytes, mime_type, prompt),
                                timeout=300
                            )
                        except asyncio.TimeoutError:
                            logger.error("[DAEMON] Таймаут воркера Vision (Gemini).")
                            await self._send_chunked("⚠️ Таймаут генерации. Пропускаем фото.")
                            continue
                        except Exception as e:
                            logger.error(f"[DAEMON] Ошибка воркера: {e}")
                            if "quota" in str(e).lower() or "429" in str(e):
                                await self._send_chunked("⏸ Квоты исчерпаны. Засыпаю на 5 часов...")
                                await asyncio.sleep(5 * 3600)
                            continue

                        status = vision_resp.get("status")
                        text = vision_resp.get("text", "")

                        if status == "error":
                            error_msg = vision_resp.get("error", "Неизвестная ошибка")
                            if "quota" in error_msg.lower() or "429" in error_msg:
                                await self._send_chunked("⏸ Квоты исчерпаны. Засыпаю на 5 часов...")
                                await asyncio.sleep(5 * 3600)
                            else:
                                logger.error(f"[DAEMON] Ошибка Vision: {error_msg}")
                        else:
                            # Успешно
                            msg = f"📸 **Фото найдено:** {image_url}\n\n📝 **Описание сцены:**\n{text}"
                            await self._send_chunked(msg)

                # Пауза между запросами для предотвращения спама (в рамках цикла)
                await asyncio.sleep(10)

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"[DAEMON] Ошибка цикла: {e}")
                await asyncio.sleep(60)
