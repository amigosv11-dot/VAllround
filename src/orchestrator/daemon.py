import asyncio
import logging
import httpx
import base64
from typing import Callable, Coroutine
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback: Callable[[str], Coroutine]):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None
        self.seen_urls = set()
        self.client = None
        self.prompt = "Опиши подробно это фото из Бангладеш с разных ракурсов и подробно опиши окружение для постановки сцены максимально приближенной к реальности. разрешаю запуск скриптов"

    def start(self):
        if self._task is None:
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run())
            logger.info("[DAEMON] Запущен.")

    async def stop(self):
        self._stop_event.set()
        if self._task:
            await self._task
            self._task = None
        logger.info("[DAEMON] Остановлен.")

    async def _run(self):
        try:
            self.client = httpx.AsyncClient(timeout=30.0)
            headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}
            offset = 0

            while not self._stop_event.is_set():
                params = {
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": "Bangladesh",
                    "gsrnamespace": "6",
                    "prop": "imageinfo",
                    "iiprop": "url",
                    "format": "json",
                    "gsrlimit": "10",
                    "gsroffset": str(offset)
                }

                try:
                    resp = await self.client.get("https://commons.wikimedia.org/w/api.php", params=params, headers=headers)
                    data = resp.json()

                    pages = data.get("query", {}).get("pages", {})
                    if not pages:
                        offset = 0
                        await asyncio.sleep(60)
                        continue

                    if "continue" in data and "gsroffset" in data["continue"]:
                        offset = data["continue"]["gsroffset"]
                    else:
                        offset = 0

                    for page_id, page_data in pages.items():
                        if self._stop_event.is_set():
                            break

                        imageinfo = page_data.get("imageinfo", [])
                        if not imageinfo:
                            continue

                        url = imageinfo[0].get("url", "")
                        if not url or url in self.seen_urls:
                            continue

                        ext = url.split('.')[-1].lower()
                        if ext not in ["jpg", "jpeg", "png", "webp"]:
                            continue

                        self.seen_urls.add(url)

                        try:
                            img_resp = await self.client.get(url, headers=headers)
                            if img_resp.status_code != 200:
                                continue

                            mime_type = f"image/{ext if ext != 'jpg' else 'jpeg'}"
                            b64_data = base64.b64encode(img_resp.content).decode("utf-8")

                            question = [
                                {"inline_data": {"mime_type": mime_type, "data": b64_data}},
                                self.prompt
                            ]

                            gemini_resp = await asyncio.wait_for(ask_gemini(question), timeout=300)

                            status = gemini_resp.get("status")
                            error_msg = gemini_resp.get("error", "")

                            if status == "error" and ("429" in error_msg or "quota" in error_msg.lower()):
                                logger.warning("[DAEMON] Квота исчерпана, спим 5 часов.")
                                await asyncio.sleep(5 * 3600)
                                continue

                            text = gemini_resp.get("text", "")
                            if text:
                                try:
                                    await self.send_message_callback(f"🖼 **Фото:** {url}\n\n📝 **Описание:**\n{text[:1000]}...")
                                except Exception as e:
                                    logger.error(f"[DAEMON] Ошибка коллбэка: {e}")

                        except asyncio.TimeoutError:
                            logger.warning(f"[DAEMON] Таймаут обработки {url}")
                        except Exception as e:
                            logger.error(f"[DAEMON] Ошибка обработки фото {url}: {e}")

                        await asyncio.sleep(5) # Rate limit protection between photos

                except Exception as e:
                    logger.error(f"[DAEMON] Ошибка поиска: {e}")
                    await asyncio.sleep(60)

        finally:
            if self.client:
                await self.client.aclose()
            try:
                await self.send_message_callback("🔴 Даемон парсинга был остановлен.")
            except Exception as e:
                logger.error(f"[DAEMON] Ошибка коллбэка при остановке: {e}")
