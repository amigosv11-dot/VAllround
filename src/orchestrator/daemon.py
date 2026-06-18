import asyncio
import logging
import httpx
import base64
import os
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, callback):
        self.callback = callback
        self._stop_event = asyncio.Event()
        self._task = None
        self.seen_urls = set()
        self.client = None

    async def _interruptible_sleep(self, duration: float):
        """Спит указанное время (сек), проверяя флаг остановки каждые 0.5с."""
        intervals = int(duration / 0.5)
        for _ in range(intervals):
            if self._stop_event.is_set():
                break
            await asyncio.sleep(0.5)
        # Остаток времени
        remainder = duration % 0.5
        if remainder > 0 and not self._stop_event.is_set():
            await asyncio.sleep(remainder)

    def start(self):
        """Запускает фоновую задачу, если она еще не запущена."""
        if self._task is None:
            self._stop_event.clear()
            if getattr(self, 'client', None) is None or self.client.is_closed:
                self.client = httpx.AsyncClient(timeout=30.0)
            self._task = asyncio.create_task(self._run())
            logger.info("[DAEMON] ParserDaemon started.")

    def stop(self):
        """Останавливает фоновую задачу."""
        self._stop_event.set()
        logger.info("[DAEMON] ParserDaemon stop signal sent.")

    async def _run(self):
        """Основной цикл демона."""
        API_URL = "https://commons.wikimedia.org/w/api.php"
        headers = {'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'}
        continue_params = {}

        try:
            while not self._stop_event.is_set():
                params = {
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": "Bangladesh",
                    "gsrnamespace": "6", # Ограничиваем поиск только файлами
                    "prop": "imageinfo",
                    "iiprop": "url",
                    "format": "json"
                }
                params.update(continue_params)

                try:
                    resp = await self.client.get(API_URL, params=params, headers=headers, timeout=30.0)

                    if resp.status_code == 429:
                        logger.warning("[DAEMON] Quota exhausted (429). Sleeping for 5 hours.")
                        await self._interruptible_sleep(5 * 3600)
                        continue

                    resp.raise_for_status()
                    data = resp.json()

                except httpx.RequestError as e:
                    logger.error(f"[DAEMON] HTTP error: {e}. Sleeping 60s.")
                    await self._interruptible_sleep(60.0)
                    continue
                except Exception as e:
                    logger.error(f"[DAEMON] Unexpected error: {e}. Sleeping 60s.")
                    await self._interruptible_sleep(60.0)
                    continue

                if not data:
                    logger.error("[DAEMON] Received empty or None data. Sleeping 60s.")
                    await self._interruptible_sleep(60.0)
                    continue

                if 'error' in data and data['error'].get('code') == 'quota':
                    logger.warning("[DAEMON] API quota limit reached. Sleeping for 5 hours.")
                    await self._interruptible_sleep(5 * 3600)
                    continue

                pages = data.get("query", {}).get("pages", {})

                if not pages:
                    logger.info("[DAEMON] No images found. Sleeping 60s.")
                    await self._interruptible_sleep(60.0)
                    continue

                for page_id, page_info in pages.items():
                    if self._stop_event.is_set():
                        break

                    image_info = page_info.get("imageinfo", [])
                    if not image_info:
                        continue

                    url = image_info[0].get("url")
                    if not url or url in self.seen_urls:
                        continue

                    self.seen_urls.add(url)
                    logger.info(f"[DAEMON] Found new image: {url}")

                    try:
                        # Download image
                        img_resp = await self.client.get(url, headers=headers, timeout=30.0)
                        img_resp.raise_for_status()
                        img_bytes = img_resp.content

                        # Infer mime type
                        ext = os.path.splitext(url)[1].lower()
                        mime_type = "image/jpeg"
                        if ext == ".png":
                            mime_type = "image/png"
                        elif ext == ".webp":
                            mime_type = "image/webp"

                        b64_data = base64.b64encode(img_bytes).decode("utf-8")

                        # Process with Gemini
                        gemini_prompt = "Опиши подробно, что изображено на фото. Это нужно для постановки сцены максимально приближенной к реальности. Разрешаю запускать скрипты для парсинга и серфинга."
                        gemini_payload = [
                            gemini_prompt,
                            {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                        ]

                        gemini_result = await asyncio.wait_for(
                            ask_gemini(gemini_payload, model="gemini-2.0-flash"),
                            timeout=60.0
                        )

                        if gemini_result.get("status") != "ok":
                            logger.error(f"[DAEMON] Gemini failed: {gemini_result.get('error')}")
                            continue

                        gemini_text = gemini_result.get("text", "")
                        if not gemini_text:
                            logger.warning("[DAEMON] Gemini returned empty text.")
                            continue

                        # Process with Claude
                        claude_prompt = f"На основе описания от другой модели, напиши подробное и качественное описание окружения для постановки сцены максимально приближенной к реальности. Учитывай все детали.\nОписание: {gemini_text}\nURL фото: {url}\nРазрешаю запускать скрипты для парсинга и серфинга."

                        claude_result = await asyncio.wait_for(
                            ask_claude(claude_prompt, model="claude-opus"),
                            timeout=60.0
                        )

                        if claude_result.get("status") != "ok":
                            logger.error(f"[DAEMON] Claude failed: {claude_result.get('error')}")
                            continue

                        claude_text = claude_result.get("text", "")
                        if not claude_text:
                            logger.warning("[DAEMON] Claude returned empty text.")
                            continue

                        # Execute callback
                        if self.callback:
                            await self.callback(url, claude_text)

                    except asyncio.TimeoutError:
                        logger.error("[DAEMON] AI processing timed out.")
                    except Exception as e:
                        logger.error(f"[DAEMON] Error processing image {url}: {e}")

                    # Sleep between items
                    await self._interruptible_sleep(5.0)

                # Handle pagination
                cont = data.get("continue")
                if cont:
                    continue_params = cont
                else:
                    logger.info("[DAEMON] Pagination ended. Resetting and sleeping 60s.")
                    continue_params = {}
                    await self._interruptible_sleep(60.0)

        finally:
            if self.client and not self.client.is_closed:
                await self.client.aclose()
            self._task = None
            logger.info("[DAEMON] ParserDaemon stopped.")
