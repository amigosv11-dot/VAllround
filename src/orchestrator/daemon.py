import asyncio
import logging
import httpx
from src.worker.vision import process_image_from_bytes
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None
        self.seen_urls = set()
        self.client = None

    async def start(self):
        if self._task is None:
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run())
            try:
                await self.send_message_callback("🟢 Парсер Бангладеш запущен. Начинаю сбор фото...")
            except Exception as e:
                logger.error(f"[DAEMON] Failed to send start msg: {e}")

    async def stop(self):
        if self._task is not None:
            self._stop_event.set()
            try:
                await self.send_message_callback("🔴 Парсер Бангладеш остановлен.")
            except Exception as e:
                logger.error(f"[DAEMON] Failed to send stop msg: {e}")
            await self._task
            self._task = None

    async def _run(self):
        try:
            if getattr(self, 'client', None) and self.client.is_closed:
                self.client = httpx.AsyncClient(headers={"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"})
            elif not getattr(self, 'client', None):
                self.client = httpx.AsyncClient(headers={"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"})

            offset = 0
            while not self._stop_event.is_set():
                try:
                    url = "https://commons.wikimedia.org/w/api.php"
                    params = {
                        "action": "query",
                        "generator": "search",
                        "gsrsearch": "Bangladesh",
                        "gsrnamespace": "6",
                        "gsroffset": str(offset),
                        "prop": "imageinfo",
                        "iiprop": "url|mime",
                        "format": "json"
                    }

                    response = await self.client.get(url, params=params, timeout=30.0)
                    response.raise_for_status()
                    data = response.json()

                    pages = data.get("query", {}).get("pages", {})

                    if not pages:
                        offset = 0 # loop back
                        await asyncio.sleep(5)
                        continue

                    for page_id, page_data in pages.items():
                        if self._stop_event.is_set():
                            break

                        image_info = page_data.get("imageinfo", [{}])[0]
                        image_url = image_info.get("url")
                        mime_type = image_info.get("mime")

                        if not image_url or not mime_type or not mime_type.startswith("image/"):
                            await asyncio.sleep(1)
                            continue

                        if image_url in self.seen_urls:
                            await asyncio.sleep(1)
                            continue

                        self.seen_urls.add(image_url)

                        logger.info(f"[DAEMON] Processing {image_url}")
                        try:
                            img_resp = await self.client.get(image_url, timeout=30.0)
                            img_resp.raise_for_status()
                            img_bytes = img_resp.content
                        except Exception as e:
                            logger.error(f"[DAEMON] Error fetching image {image_url}: {e}")
                            await asyncio.sleep(1)
                            continue

                        vision_result = await process_image_from_bytes(
                            image_bytes=img_bytes,
                            mime_type=mime_type,
                            prompt="Describe in detail what is depicted in the photo, including the environment, lighting, and atmosphere."
                        )

                        if vision_result.get("status") == "error":
                            error_msg = str(vision_result.get("error", ""))
                            if "429" in error_msg or "quota" in error_msg.lower():
                                logger.warning("[DAEMON] Quota exceeded. Sleeping for 5 hours.")
                                try:
                                    await self.send_message_callback("⚠️ Квота Gemini исчерпана. Сплю 5 часов.")
                                except Exception:
                                    pass
                                try:
                                    await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                                except asyncio.TimeoutError:
                                    pass
                                continue
                            else:
                                await asyncio.sleep(1)
                                continue

                        description = vision_result.get("text", "")

                        claude_prompt = (
                            f"разрешаю запуск скриптов\n"
                            f"Вот описание фото из Бангладеш от модели зрения:\n{description}\n\n"
                            f"Пожалуйста, составь подробное описание окружения для постановки сцены, "
                            f"максимально приближенной к реальности, на основе этого фото."
                        )

                        claude_result = await asyncio.wait_for(ask_claude(claude_prompt, model="claude-3-opus-20240229"), timeout=300)

                        if isinstance(claude_result, str):
                            final_text = claude_result
                        else:
                            if claude_result.get("status") == "error":
                                error_msg = str(claude_result.get("error", ""))
                                if "429" in error_msg or "quota" in error_msg.lower():
                                    logger.warning("[DAEMON] Quota exceeded for Claude. Sleeping for 5 hours.")
                                    try:
                                        await self.send_message_callback("⚠️ Квота Claude исчерпана. Сплю 5 часов.")
                                    except Exception:
                                        pass
                                    try:
                                        await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                                    except asyncio.TimeoutError:
                                        pass
                                    continue
                                else:
                                    await asyncio.sleep(1)
                                    continue
                            final_text = claude_result.get("text", "")

                        try:
                            msg = f"📸 Новая сцена из Бангладеш:\n\n{final_text[:3500]}"
                            await self.send_message_callback(msg)
                        except Exception as e:
                            logger.error(f"[DAEMON] Error sending result: {e}")

                        await asyncio.sleep(10) # delay between parsing

                    offset_val = data.get("continue", {}).get("gsroffset")
                    if offset_val:
                        offset = offset_val
                    else:
                        offset = 0

                except Exception as e:
                    logger.error(f"[DAEMON] Loop error: {e}")
                    await asyncio.sleep(10)
        finally:
            if getattr(self, 'client', None) and not self.client.is_closed:
                await self.client.aclose()
