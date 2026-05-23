import asyncio
import logging
import base64
import httpx
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None
        self.seen_urls = set()
        self.client = httpx.AsyncClient(headers={"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"})

    def start(self):
        if self._task is None:
            self._stop_event.clear()
            if getattr(self, 'client', None) and self.client.is_closed:
                self.client = httpx.AsyncClient(headers={"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"})
            self._task = asyncio.create_task(self._run())
            logger.info("ParserDaemon started")

    async def stop(self):
        self._stop_event.set()
        if self._task:
            try:
                await asyncio.wait_for(self._task, timeout=10.0)
            except asyncio.TimeoutError:
                pass
            self._task = None
            if not self.client.is_closed:
                await self.client.aclose()
            logger.info("ParserDaemon stopped")

    async def _safe_send_message(self, message: str):
        try:
            if self.send_message_callback:
                await self.send_message_callback(message)
        except Exception as e:
            logger.error(f"Error sending message: {e}")

    async def _run(self):
        try:
            await self._safe_send_message("Запущен парсинг изображений из Бангладеш...")
            offset = 0
            while not self._stop_event.is_set():
                url = "https://commons.wikimedia.org/w/api.php"
                params = {
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": "Bangladesh",
                    "gsrnamespace": "6",
                    "gsrlimit": "10",
                    "gsroffset": str(offset),
                    "prop": "imageinfo",
                    "iiprop": "url",
                    "format": "json"
                }

                try:
                    response = await self.client.get(url, params=params)
                    response.raise_for_status()
                    data = response.json()
                except Exception as e:
                    logger.error(f"Error fetching from Wikimedia API: {e}")
                    await asyncio.sleep(60)
                    continue

                if not data or "query" not in data or "pages" not in data["query"]:
                    logger.info("No more pages found, resetting offset.")
                    offset = 0
                    await asyncio.sleep(60)
                    continue

                if "continue" in data and "gsroffset" in data["continue"]:
                    offset = data["continue"]["gsroffset"]
                else:
                    offset = 0

                pages = data["query"]["pages"]
                for page_id, page_info in pages.items():
                    if self._stop_event.is_set():
                        break

                    if "imageinfo" not in page_info or not page_info["imageinfo"]:
                        continue

                    image_url = page_info["imageinfo"][0].get("url")
                    if not image_url:
                        continue

                    if not any(image_url.lower().endswith(ext) for ext in [".jpg", ".jpeg", ".png", ".webp"]):
                        continue

                    if image_url in self.seen_urls:
                        continue

                    self.seen_urls.add(image_url)

                    try:
                        img_response = await self.client.get(image_url)
                        img_response.raise_for_status()
                        img_bytes = img_response.content
                        if not img_bytes:
                            continue
                        b64_data = base64.b64encode(img_bytes).decode("utf-8")
                        mime_type = "image/jpeg"
                        if image_url.lower().endswith(".png"):
                            mime_type = "image/png"
                        elif image_url.lower().endswith(".webp"):
                            mime_type = "image/webp"

                        prompt = "Подробно опиши окружение на этом фото из Бангладеш с разных ракурсов для постановки сцены максимально приближенной к реальности. разрешаю запуск скриптов."

                        contents = [
                            {
                                "role": "user",
                                "parts": [
                                    {"text": prompt},
                                    {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                                ]
                            }
                        ]

                        try:
                            gemini_response = await asyncio.wait_for(ask_gemini(contents), timeout=300)

                            status = gemini_response.get("status")
                            error_msg = str(gemini_response.get("error", "")).lower()

                            if status == "error" and ("429" in error_msg or "quota" in error_msg):
                                logger.warning("Quota exhausted, sleeping for 5 hours")
                                await self._safe_send_message("Квота API исчерпана. Ожидание 5 часов...")

                                # Sleep for 5 hours cooperatively
                                try:
                                    await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                                except asyncio.TimeoutError:
                                    pass
                                continue

                            text = gemini_response.get("text", "")
                            if text:
                                msg = f"Новое фото из Бангладеш:\n{image_url}\n\nОписание:\n{text[:3000]}"
                                await self._safe_send_message(msg)

                        except asyncio.TimeoutError:
                            logger.error("Timeout waiting for Gemini API")
                            continue

                    except Exception as e:
                        logger.error(f"Error processing image {image_url}: {e}")

                    # Inner sleep to prevent tight loops
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=10)
                    except asyncio.TimeoutError:
                        pass

        except asyncio.CancelledError:
            pass
        except Exception as e:
            import traceback
            logger.error(f"Unexpected error in ParserDaemon: {e}\n{traceback.format_exc()}")
        finally:
            await self._safe_send_message("Парсинг остановлен.")
