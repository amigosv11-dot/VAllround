import asyncio
import logging
import httpx
import base64
from typing import Callable

from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback: Callable = None):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None
        self.seen_urls = set()
        self.client = None

    async def start(self):
        """Starts the daemon."""
        if self._task is None:
            self._stop_event.clear()
            # If client is not initialized or closed, we re-instantiate
            if getattr(self, 'client', None) is None or self.client.is_closed:
                self.client = httpx.AsyncClient(timeout=30.0)
            self._task = asyncio.create_task(self._run_loop())
            logger.info("ParserDaemon started.")
            await self._safe_send_message("🟢 Парсер запущен.")

    async def stop(self):
        """Stops the daemon gracefully."""
        if self._task is not None:
            self._stop_event.set()
            # Wait for task to finish its current loop iteration gracefully
            await self._task
            self._task = None
            if self.client and not self.client.is_closed:
                await self.client.aclose()
            logger.info("ParserDaemon stopped.")
            await self._safe_send_message("🔴 Парсер остановлен.")

    async def _safe_send_message(self, text: str):
        if self.send_message_callback:
            try:
                await self.send_message_callback(text)
            except Exception as e:
                logger.error(f"Failed to send message via callback: {e}")

    async def _run_loop(self):
        try:
            offset = 0
            while not self._stop_event.is_set():
                try:
                    url = f"https://commons.wikimedia.org/w/api.php"
                    params = {
                        "action": "query",
                        "generator": "search",
                        "gsrsearch": "Bangladesh",
                        "gsrnamespace": "6",
                        "prop": "imageinfo",
                        "iiprop": "url",
                        "format": "json",
                        "gsroffset": offset
                    }
                    headers = {
                        "User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"
                    }
                    resp = await self.client.get(url, params=params, headers=headers)

                    if resp.status_code == 429 or "quota" in resp.text.lower():
                        logger.warning("Quota exhausted, sleeping for 5 hours...")
                        await self._safe_send_message("⚠️ Квота исчерпана. Сплю 5 часов...")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                        except asyncio.TimeoutError:
                            pass
                        continue

                    resp.raise_for_status()
                    data = resp.json()

                    if not data:
                        logger.warning("Empty data received.")
                        await self._sleep_short()
                        continue

                    query_data = data.get("query")
                    if not query_data:
                        logger.warning("No query data received.")
                        await self._sleep_short()
                        continue

                    pages = query_data.get("pages", {})

                    for page_id, page_info in pages.items():
                        if self._stop_event.is_set():
                            break

                        imageinfo = page_info.get("imageinfo")
                        if not imageinfo:
                            continue

                        image_url = imageinfo[0].get("url")
                        if not image_url:
                            continue

                        if image_url in self.seen_urls:
                            continue

                        # Validate extensions
                        ext = image_url.split('.')[-1].lower()
                        if ext not in ['jpg', 'jpeg', 'png', 'webp']:
                            continue

                        self.seen_urls.add(image_url)
                        logger.info(f"Processing image: {image_url}")

                        await self._process_image(image_url)

                        # Short sleep between items to not overload APIS
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=2.0)
                        except asyncio.TimeoutError:
                            pass

                    # Pagination
                    continue_data = data.get("continue")
                    if continue_data:
                        offset = continue_data.get("gsroffset", 0)
                    else:
                        offset = 0 # restart from 0 if we hit the end

                    await self._sleep_short()

                except httpx.HTTPError as e:
                    logger.error(f"HTTP error during parsing: {e}")
                    await self._sleep_short()
                except Exception as e:
                    logger.error(f"Unexpected error in parsing loop: {e}")
                    if "quota" in str(e).lower() or "429" in str(e):
                        logger.warning("Quota exhausted in exception, sleeping for 5 hours...")
                        await self._safe_send_message("⚠️ Квота исчерпана (ошибка). Сплю 5 часов...")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                        except asyncio.TimeoutError:
                            pass
                    else:
                        await self._sleep_short()
        finally:
            logger.info("ParserDaemon _run_loop exited.")

    async def _sleep_short(self):
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=5.0)
        except asyncio.TimeoutError:
            pass

    async def _process_image(self, image_url: str):
        prompt = (
            "Опиши подробно окружение на этом фото для постановки сцены максимально приближенной к реальности "
            "(в Бангладеш). У тебя есть permission to run scripts to parse and surf."
        )

        final_description = f"📷 Найден ракурс Бангладеш:\n{image_url}\n\n"

        # 1. Ask Claude
        claude_prompt = f"{prompt}\nURL: {image_url}"
        try:
            claude_result = await asyncio.wait_for(
                ask_claude(claude_prompt),
                timeout=120.0
            )
            if claude_result.get("status") == "ok":
                text = claude_result.get("text")
                if text:
                     logger.info(f"[CLAUDE] Description generated: {text[:100]}...")
                     final_description += f"🤖 **Claude**: {text}\n\n"
            elif "quota" in claude_result.get("error", "").lower() or "429" in claude_result.get("error", ""):
                 raise Exception("Quota 429")
        except asyncio.TimeoutError:
            logger.error("Timeout asking Claude")
        except Exception as e:
            logger.error(f"Error asking Claude: {e}")
            if "quota" in str(e).lower() or "429" in str(e):
                raise e

        # 2. Ask Gemini
        try:
            image_resp = await self.client.get(image_url)
            image_resp.raise_for_status()
            image_bytes = image_resp.content
            b64_data = base64.b64encode(image_bytes).decode("utf-8")

            ext = image_url.split('.')[-1].lower()
            mime_type = "image/jpeg"
            if ext == "png":
                mime_type = "image/png"
            elif ext == "webp":
                mime_type = "image/webp"

            gemini_prompt = [
                {"text": prompt},
                {"inline_data": {"mime_type": mime_type, "data": b64_data}}
            ]

            gemini_result = await asyncio.wait_for(
                ask_gemini(gemini_prompt),
                timeout=120.0
            )
            if gemini_result.get("status") == "ok":
                text = gemini_result.get("text")
                if text:
                     logger.info(f"[GEMINI] Description generated: {text[:100]}...")
                     final_description += f"🤖 **Gemini**: {text}\n\n"
            elif "quota" in gemini_result.get("error", "").lower() or "429" in gemini_result.get("error", ""):
                 raise Exception("Quota 429")
        except asyncio.TimeoutError:
            logger.error("Timeout asking Gemini")
        except Exception as e:
            logger.error(f"Error asking Gemini: {e}")
            if "quota" in str(e).lower() or "429" in str(e):
                raise e

        if "🤖" in final_description:
             await self._safe_send_message(final_description)
