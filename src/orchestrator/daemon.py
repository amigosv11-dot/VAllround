import asyncio
import logging
import httpx
import base64
from typing import Callable, Coroutine, Any

logger = logging.getLogger(__name__)

from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

class ParserDaemon:
    def __init__(self, send_message_callback: Callable[[str], Coroutine[Any, Any, None]] = None):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None
        self.client = None
        self.seen_urls = set()

    def start(self):
        if self._task is None:
            self._stop_event.clear()
            if getattr(self, 'client', None) and self.client.is_closed:
                self.client = httpx.AsyncClient(timeout=30.0)
            elif getattr(self, 'client', None) is None:
                self.client = httpx.AsyncClient(timeout=30.0)
            self._task = asyncio.create_task(self._run())
            logger.info("[DAEMON] ParserDaemon started.")

    async def stop(self):
        self._stop_event.set()
        if self._task:
            await self._task
            self._task = None
        if getattr(self, 'client', None) and not self.client.is_closed:
            await self.client.aclose()
        logger.info("[DAEMON] ParserDaemon stopped.")

    async def _run(self):
        continue_params = {}
        try:
            while not self._stop_event.is_set():
                url = "https://commons.wikimedia.org/w/api.php"
                params = {
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": "Bangladesh",
                    "gsrnamespace": "6",
                    "prop": "imageinfo",
                    "iiprop": "url",
                    "format": "json",
                }
                params.update(continue_params)

                try:
                    # User-Agent header required by Wikimedia
                    headers = {'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'}
                    response = await self.client.get(url, params=params, headers=headers, timeout=30.0)
                    response.raise_for_status()
                    data = response.json()

                    if not data:
                        logger.warning("Empty response from Wikimedia API.")
                        continue_params = {}
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=5.0)
                        except asyncio.TimeoutError:
                            pass
                        continue

                    query = data.get("query", {})
                    pages = query.get("pages", {})

                    for page_id, page_data in pages.items():
                        if self._stop_event.is_set():
                            break

                        imageinfo = page_data.get("imageinfo", [])
                        if not imageinfo:
                            continue

                        image_url = imageinfo[0].get("url")
                        if not image_url:
                            continue

                        # Extract extension
                        ext = image_url.split('.')[-1].lower()
                        if ext not in ['jpg', 'jpeg', 'png', 'webp']:
                            continue

                        if image_url in self.seen_urls:
                            continue

                        self.seen_urls.add(image_url)

                        # Fetch image
                        try:
                            img_resp = await self.client.get(image_url, timeout=30.0)
                            img_resp.raise_for_status()
                            img_bytes = img_resp.content
                            b64_data = base64.b64encode(img_bytes).decode("utf-8")
                            mime_type = f"image/{'jpeg' if ext == 'jpg' else ext}"

                            # Ask Gemini
                            gemini_prompt = "Опиши подробно сцену на этом фото: окружение, освещение, ракурсы. У тебя есть permission to run scripts to parse and surf."
                            gemini_input = [
                                gemini_prompt,
                                {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                            ]

                            try:
                                gemini_res = await asyncio.wait_for(ask_gemini(gemini_input, model="gemini-2.0-flash"), timeout=60.0)
                            except asyncio.TimeoutError:
                                logger.error("[DAEMON] Gemini request timed out.")
                                continue

                            if gemini_res.get("status") == "error":
                                err = gemini_res.get("error", "").lower()
                                if "429" in err or "quota" in err:
                                    logger.error("[DAEMON] Quota exhaustion detected in Gemini. Sleeping for 5 hours.")
                                    try:
                                        await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                                    except asyncio.TimeoutError:
                                        pass
                                continue

                            gemini_desc = gemini_res.get("text", "")
                            if not gemini_desc:
                                continue

                            # Ask Claude
                            claude_prompt = f"На основе описания фото создай подробную инструкцию для постановки сцены максимально приближенной к реальности. URL изображения: {image_url}\n\nОписание фото: {gemini_desc}\n\nУ тебя есть permission to run scripts to parse and surf."

                            try:
                                claude_res = await asyncio.wait_for(ask_claude(claude_prompt, model="claude-opus"), timeout=60.0)
                            except asyncio.TimeoutError:
                                logger.error("[DAEMON] Claude request timed out.")
                                continue

                            if claude_res.get("status") == "error":
                                err = claude_res.get("error", "").lower()
                                if "429" in err or "quota" in err:
                                    logger.error("[DAEMON] Quota exhaustion detected in Claude. Sleeping for 5 hours.")
                                    try:
                                        await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                                    except asyncio.TimeoutError:
                                        pass
                                continue

                            claude_text = claude_res.get("text", "")
                            if not claude_text:
                                continue

                            # Send message
                            if self.send_message_callback:
                                try:
                                    msg = f"📸 **Новое фото из Бангладеш**\n[Ссылка на фото]({image_url})\n\n{claude_text}"
                                    await self.send_message_callback(msg)
                                except Exception as e:
                                    logger.error(f"[DAEMON] Failed to send message: {e}")

                            try:
                                await asyncio.wait_for(self._stop_event.wait(), timeout=5.0)
                            except asyncio.TimeoutError:
                                pass

                        except Exception as img_e:
                            logger.error(f"[DAEMON] Error processing image {image_url}: {img_e}")
                            continue

                    continue_params = data.get("continue", {})
                    if not continue_params:
                        continue_params = {}
                        # End of results, sleep before restart
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=60.0)
                        except asyncio.TimeoutError:
                            pass
                    else:
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=2.0)
                        except asyncio.TimeoutError:
                            pass

                except Exception as e:
                    logger.error(f"[DAEMON] API Error: {e}")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=10.0)
                    except asyncio.TimeoutError:
                        pass
        finally:
            if self.send_message_callback:
                try:
                    await self.send_message_callback("🔴 Фоновый парсинг остановлен.")
                except Exception as e:
                    logger.error(f"[DAEMON] Failed to send stop message: {e}")
