import asyncio
import logging
import base64
import httpx
from typing import Callable, Coroutine
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback: Callable[[str], Coroutine]):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None
        self.seen_urls = set()
        self.client = None
        self._continue_token = None

    async def _safe_send_message(self, message: str):
        try:
            await self.send_message_callback(message)
        except Exception as e:
            logger.error(f"[Daemon] Error sending message: {e}")

    async def start(self):
        if self._task is not None:
            logger.warning("[Daemon] Already running.")
            return

        if getattr(self, 'client', None) is None or self.client.is_closed:
            self.client = httpx.AsyncClient(timeout=30.0)

        self._stop_event.clear()
        self._task = asyncio.create_task(self._run_loop())
        await self._safe_send_message("🟢 Парсинг запущен.")

    async def stop(self):
        if self._task is None:
            return
        self._stop_event.set()
        # await self._task  # Don't await directly, it might be cancelled
        self._task = None
        await self._safe_send_message("🔴 Парсинг остановлен.")

    async def _run_loop(self):
        try:
            while not self._stop_event.is_set():
                await self._process_cycle()

                # Sleep before next cycle
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=30.0)
                except asyncio.TimeoutError:
                    pass
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error(f"[Daemon] Loop exception: {e}")
            await self._safe_send_message(f"⚠️ Ошибка в цикле парсинга: {e}")
        finally:
            if self.client and not self.client.is_closed:
                await self.client.aclose()
            self._task = None

    async def _process_cycle(self):
        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "generator": "search",
            "gsrsearch": "Bangladesh",
            "gsrnamespace": "6",
            "prop": "imageinfo",
            "iiprop": "url",
            "format": "json"
        }

        if self._continue_token:
            params.update(self._continue_token)

        headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}

        try:
            response = await self.client.get(url, params=params, headers=headers)
            response.raise_for_status()
            data = response.json()

            if not data or "query" not in data or "pages" not in data:
                if "continue" not in data:
                    self._continue_token = None
                return

            self._continue_token = data.get("continue")

            pages = data["query"]["pages"]
            for page_id, page_info in pages.items():
                if self._stop_event.is_set():
                    break

                image_info = page_info.get("imageinfo", [{}])[0]
                image_url = image_info.get("url")

                if not image_url or image_url in self.seen_urls:
                    continue

                if not any(image_url.lower().endswith(ext) for ext in [".jpg", ".jpeg", ".png", ".webp"]):
                    self.seen_urls.add(image_url)
                    continue

                self.seen_urls.add(image_url)
                await self._process_image(image_url)

        except httpx.HTTPStatusError as e:
            if e.response.status_code == 429:
                await self._handle_quota_exhausted()
            else:
                logger.error(f"[Daemon] HTTP Error: {e}")
        except Exception as e:
            logger.error(f"[Daemon] Error fetching images: {e}")

    async def _process_image(self, image_url: str):
        prompt = "Опиши подробно окружение на этом фото из Бангладеш для постановки сцены максимально приближенной к реальности. Обрати внимание на детали: архитектуру, природу, людей, предметы быта, освещение и атмосферу."

        try:
            # Download image bytes
            headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}
            img_response = await self.client.get(image_url, headers=headers)
            img_response.raise_for_status()
            img_bytes = img_response.content

            b64_data = base64.b64encode(img_bytes).decode("utf-8")

            mime_type = "image/jpeg"
            if image_url.lower().endswith(".png"):
                mime_type = "image/png"
            elif image_url.lower().endswith(".webp"):
                mime_type = "image/webp"

            gemini_input = [
                {"text": prompt},
                {"inline_data": {"mime_type": mime_type, "data": b64_data}}
            ]

            response = await asyncio.wait_for(
                ask_gemini(question=gemini_input),
                timeout=300.0
            )

            status = response.get("status")
            if status == "error":
                error_msg = response.get("error", "")
                if "quota" in error_msg.lower():
                    await self._handle_quota_exhausted()
                else:
                    logger.error(f"[Daemon] Vision error: {error_msg}")
            elif status == "ok":
                text = response.get("text", "")
                if isinstance(text, str) and text.strip():
                     await self._safe_send_message(f"📷 Обработано фото: {image_url}\n\nОписание:\n{text[:500]}...")

        except asyncio.TimeoutError:
            logger.warning(f"[Daemon] Timeout processing image {image_url}")
        except Exception as e:
             logger.error(f"[Daemon] Error processing image: {e}")

    async def _handle_quota_exhausted(self):
        logger.warning("[Daemon] API Quota exhausted. Sleeping for 5 hours.")
        await self._safe_send_message("⏳ Лимиты API исчерпаны. Пауза 5 часов.")
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
        except asyncio.TimeoutError:
            pass
