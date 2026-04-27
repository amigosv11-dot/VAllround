import asyncio
import logging
import httpx
from src.worker.claude_worker import ask_claude
from src.worker.vision import process_pdf_from_bytes, ask_gemini, VISION_MODEL, process_image_from_bytes

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback):
        self.send_message = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None
        self.offset = 0

    async def start(self):
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_loop())
            await self._send_chunked("🟢 Парсер Бангладеш запущен!")
            logger.info("ParserDaemon started")

    async def stop(self):
        self._stop_event.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        await asyncio.sleep(0)
        await self._send_chunked("🔴 Парсер Бангладеш остановлен!")
        logger.info("ParserDaemon stopped")

    async def _send_chunked(self, text: str):
        chunk_size = 4000
        for i in range(0, len(text), chunk_size):
            chunk = text[i:i+chunk_size]
            try:
                await self.send_message(chunk)
            except Exception as e:
                logger.error(f"Failed to send message chunk: {e}")

    async def _fetch_wikimedia_images(self, query="Bangladesh", limit=5):
        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "format": "json",
            "prop": "imageinfo",
            "generator": "search",
            "gsrsearch": f"filetype:bitmap {query}",
            "gsrlimit": limit,
            "gsroffset": self.offset,
            "iiprop": "url|extmetadata",
        }
        headers = {
            "User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"
        }
        try:
            async with httpx.AsyncClient() as client:
                resp = await client.get(url, params=params, headers=headers)
                resp.raise_for_status()
                data = resp.json()

                if "query" not in data or "pages" not in data["query"]:
                    return []

                images = []
                for page_id, page in data["query"]["pages"].items():
                    if "imageinfo" in page:
                        image_info = page["imageinfo"][0]
                        url = image_info.get("url")
                        title = page.get("title", "")
                        images.append({"title": title, "url": url})

                if "continue" in data and "gsroffset" in data["continue"]:
                    self.offset = data["continue"]["gsroffset"]
                else:
                    self.offset += limit

                return images
        except Exception as e:
            logger.error(f"Error fetching wikimedia images: {e}")
            return []

    async def _run_loop(self):
        try:
            while not self._stop_event.is_set():
                await asyncio.sleep(0) # yield control

                images = await self._fetch_wikimedia_images(limit=1)

                if not images:
                    await self._send_chunked("Не найдено новых изображений, ждем 5 часов.")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                    except asyncio.TimeoutError:
                        pass
                    continue

                img_url = images[0]['url']
                img_title = images[0]['title']

                # Download the image
                try:
                    async with httpx.AsyncClient() as client:
                        resp = await client.get(img_url)
                        resp.raise_for_status()
                        img_bytes = resp.content
                except Exception as e:
                    logger.error(f"Failed to download image {img_url}: {e}")
                    continue

                prompt = (
                    "Тебе дано разрешение на запуск скриптов... Нам нужен агент добывающий качественные фото "
                    "из Бангладеш с разных ракурсов и подробно описывающий окружение для постановки сцены "
                    "максимально приближенной к реальности.\n\n"
                    f"Название фото: {img_title}\n"
                    f"Ссылка на фото: {img_url}\n\n"
                    "Опиши подробно, какие детали на этом фото подходят для сцены и дай подробное описание окружения."
                )

                try:
                    response = await asyncio.wait_for(
                        process_image_from_bytes(
                            image_bytes=img_bytes,
                            mime_type="image/jpeg", # Approximate, can be improved
                            prompt=prompt
                        ),
                        timeout=300
                    )
                except asyncio.TimeoutError:
                    await self._send_chunked("⚠️ Тайм-аут запроса к Gemini Vision.")
                    continue
                except Exception as e:
                    await self._send_chunked(f"⚠️ Ошибка запроса к Gemini Vision: {e}")
                    continue

                if isinstance(response, dict) and response.get("status") == "ok":
                    text_response = response.get("text", "")
                    await self._send_chunked(f"✅ Анализ фото Бангладеш ({img_title}):\n\n{img_url}\n\n{text_response}")
                else:
                    err = response.get("error") if isinstance(response, dict) else "Unknown error"
                    await self._send_chunked(f"⚠️ Ошибка от Gemini Vision: {err}")

                # Sleep for 5 hours
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                except asyncio.TimeoutError:
                    pass
        except asyncio.CancelledError:
            logger.info("Daemon loop cancelled")
            raise
