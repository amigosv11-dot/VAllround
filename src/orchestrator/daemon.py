import asyncio
import logging
import httpx
import base64
import mimetypes
from urllib.parse import urlparse
import sys
import os

# Добавляем корневую директорию проекта в sys.path
sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_cb, send_photo_cb):
        self.send_message_cb = send_message_cb
        self.send_photo_cb = send_photo_cb
        self._task = None
        self._stop_event = asyncio.Event()
        self.seen_urls = set()
        self.continue_params = {}
        self.client = None

    async def start(self):
        if self._task is None:
            self._stop_event.clear()
            if getattr(self, 'client', None) and self.client.is_closed:
                self.client = httpx.AsyncClient(timeout=30.0)
            elif not getattr(self, 'client', None):
                self.client = httpx.AsyncClient(timeout=30.0)
            self._task = asyncio.create_task(self._run())
            logger.info("[DAEMON] Started.")

    async def stop(self):
        self._stop_event.set()
        if self._task:
            await self._task
            self._task = None
        if getattr(self, 'client', None) and not self.client.is_closed:
            await self.client.aclose()
        logger.info("[DAEMON] Stopped.")

    async def _sleep(self, delay: float):
        """Interruptible sleep that exits early if stop is requested."""
        steps = int(delay / 0.5)
        remainder = delay % 0.5
        for _ in range(steps):
            if self._stop_event.is_set():
                return
            await asyncio.sleep(0.5)
        if remainder > 0 and not self._stop_event.is_set():
            await asyncio.sleep(remainder)

    async def _run(self):
        headers = {'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'}
        try:
            while not self._stop_event.is_set():
                url = "https://commons.wikimedia.org/w/api.php"
                params = {
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrsearch": "Bangladesh",
                    "gsrnamespace": "6",
                    "prop": "imageinfo",
                    "iiprop": "url",
                    "gsrlimit": "10"
                }
                params.update(self.continue_params)

                try:
                    response = await self.client.get(url, params=params, headers=headers, timeout=30.0)
                    response.raise_for_status()
                    data = response.json()

                    if not data:
                        await self._sleep(60)
                        continue

                    query = data.get("query", {})
                    pages = query.get("pages", {})

                    if "continue" in data:
                        self.continue_params = data["continue"]
                    else:
                        self.continue_params = {}
                        await self._sleep(60) # Pause before restarting if pagination ends

                    for page_id, page_info in pages.items():
                        if self._stop_event.is_set():
                            break

                        imageinfo = page_info.get("imageinfo", [{}])[0]
                        image_url = imageinfo.get("url")

                        if not image_url or image_url in self.seen_urls:
                            await self._sleep(1)
                            continue

                        self.seen_urls.add(image_url)

                        try:
                            # 1. Download image
                            img_resp = await self.client.get(image_url, timeout=30.0)
                            img_resp.raise_for_status()
                            img_bytes = img_resp.content

                            mime_type, _ = mimetypes.guess_type(image_url)
                            if not mime_type:
                                mime_type = "image/jpeg"

                            b64_data = base64.b64encode(img_bytes).decode('utf-8')

                            # 2. Ask Gemini 2.0 Flash
                            gemini_prompt = "Опиши подробно, что изображено на этом фото, как будто подготавливаешь референс для 3D-моделирования или постановки сцены: освещение, объекты, материалы, атмосфера. Разрешено запускать скрипты для парсинга и серфинга."
                            gemini_payload = [
                                gemini_prompt,
                                {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                            ]
                            gemini_result = await asyncio.wait_for(ask_gemini(gemini_payload, model="gemini-2.0-flash"), timeout=90.0)
                            gemini_text = gemini_result.get("text", "")

                            if "error" in gemini_result and ("429" in str(gemini_result) or "quota" in str(gemini_result).lower()):
                                logger.warning("[DAEMON] Quota exceeded for Gemini. Sleeping for 5 hours.")
                                await self._sleep(5 * 3600)
                                continue

                            if not gemini_text:
                                continue

                            # 3. Ask Claude Opus
                            claude_prompt = f"На основе этого описания фото из Бангладеш, составь финальный структурированный отчет для художника: 1. Главный объект 2. Окружение 3. Освещение и цвет 4. Текстуры и материалы. Разрешено запускать скрипты для парсинга и серфинга. Описание: {gemini_text}\n\n{image_url}"
                            claude_result = await asyncio.wait_for(ask_claude(claude_prompt, model="claude-opus"), timeout=90.0)
                            claude_text = claude_result.get("text", "")

                            if "error" in claude_result and ("429" in str(claude_result) or "quota" in str(claude_result).lower()):
                                logger.warning("[DAEMON] Quota exceeded for Claude. Sleeping for 5 hours.")
                                await self._sleep(5 * 3600)
                                continue

                            if not claude_text:
                                continue

                            # 4. Send to Telegram
                            if self.send_photo_cb:
                                await self.send_photo_cb(photo=image_url)

                            if self.send_message_cb:
                                try:
                                    await self.send_message_cb(text=claude_text, parse_mode="Markdown")
                                except Exception as parse_e:
                                    logger.warning(f"[DAEMON] Markdown parse error, falling back to plain text: {parse_e}")
                                    await self.send_message_cb(text=claude_text)

                        except TimeoutError:
                            logger.error("[DAEMON] Timeout waiting for AI response.")
                        except Exception as e:
                            logger.error(f"[DAEMON] Error processing image {image_url}: {e}")
                            if "429" in str(e) or "quota" in str(e).lower():
                                logger.warning("[DAEMON] Quota exception caught. Sleeping for 5 hours.")
                                await self._sleep(5 * 3600)

                        await self._sleep(5) # Delay between images

                except Exception as e:
                    logger.error(f"[DAEMON] API error: {e}")
                    await self._sleep(60)

                await self._sleep(10) # Delay between requests
        except asyncio.CancelledError:
            pass
        finally:
            logger.info("[DAEMON] Exited run loop.")
