import asyncio
import httpx
import logging
import base64
from typing import Callable, Any, Optional

from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback: Callable[[str], Any]):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task: Optional[asyncio.Task] = None
        self.client: Optional[httpx.AsyncClient] = None
        self.seen_urls = set()
        self._continue_token = {}

    def start(self):
        """Starts the daemon in the background."""
        if self._task is None:
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_loop())
            logger.info("ParserDaemon started.")

    async def stop(self):
        """Stops the daemon."""
        if self._task:
            self._stop_event.set()
            await self._task
            self._task = None
            logger.info("ParserDaemon stopped.")

    async def _safe_send_message(self, message: str):
        try:
            res = self.send_message_callback(message)
            if asyncio.iscoroutine(res):
                await res
        except Exception as e:
            logger.error(f"[Daemon] Error sending message: {e}")

    async def _run_loop(self):
        try:
            if not getattr(self, 'client', None) or self.client.is_closed:
                self.client = httpx.AsyncClient(timeout=30.0)

            await self._safe_send_message("🟢 Парсинг запущен: поиск фото Бангладеш.")

            while not self._stop_event.is_set():
                try:
                    await self._parse_cycle()
                except Exception as e:
                    logger.error(f"[Daemon] Error in parse cycle: {e}")
                    # check for quota
                    if "429" in str(e) or "quota" in str(e).lower():
                        logger.warning("[Daemon] Quota exhausted. Sleeping for 5 hours.")
                        await self._safe_send_message("⚠️ Квота исчерпана. Сплю 5 часов.")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                        except asyncio.TimeoutError:
                            pass

                # Inner sleep mechanism to prevent tight loops
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=10.0)
                except asyncio.TimeoutError:
                    pass

        except asyncio.CancelledError:
            logger.info("[Daemon] Task cancelled.")
        except Exception as e:
            logger.error(f"[Daemon] Critical error in run loop: {e}")
        finally:
            if self.client and not self.client.is_closed:
                await self.client.aclose()
            await self._safe_send_message("🔴 Парсинг остановлен.")

    async def _parse_cycle(self):
        WIKI_URL = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "generator": "search",
            "gsrsearch": "Bangladesh",
            "gsrnamespace": "6",
            "prop": "imageinfo",
            "iiprop": "url",
            "format": "json",
            "gsrlimit": "5"
        }

        if self._continue_token:
            params.update(self._continue_token)

        headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}

        response = await self.client.get(WIKI_URL, params=params, headers=headers)
        response.raise_for_status()
        data = response.json()

        if not data:
            return

        if "continue" in data:
            self._continue_token = data["continue"]
        else:
            self._continue_token = {}

        query = data.get("query", {})
        pages = query.get("pages", {})

        for page_id, page_info in pages.items():
            imageinfo = page_info.get("imageinfo", [])
            if not imageinfo:
                continue

            url = imageinfo[0].get("url")
            if not url:
                continue

            if url in self.seen_urls:
                continue

            self.seen_urls.add(url)

            ext = url.split('.')[-1].lower()
            if ext not in ['jpg', 'jpeg', 'png', 'webp']:
                continue

            logger.info(f"[Daemon] Downloading image: {url}")
            try:
                img_resp = await self.client.get(url)
                img_resp.raise_for_status()
                img_bytes = img_resp.content
            except Exception as e:
                logger.error(f"[Daemon] Failed to download {url}: {e}")
                continue

            b64_data = base64.b64encode(img_bytes).decode('utf-8')
            mime_type = f"image/{ext if ext != 'jpg' else 'jpeg'}"

            prompt = (
                "Ты имеешь разрешение на запуск скриптов для парсинга и серфинга. "
                "Это фото из Бангладеш. Подробно опиши окружение на этом фото для постановки "
                "сцены, максимально приближенной к реальности. Укажи детали: освещение, объекты, "
                "архитектуру, людей (если есть), природу, цвета и атмосферу."
            )

            # Use multimodal prompt for gemini
            vision_input = [
                prompt,
                {"inline_data": {"mime_type": mime_type, "data": b64_data}}
            ]

            logger.info("[Daemon] Asking Gemini...")
            try:
                # Wrap with wait_for and catch TimeoutError
                gemini_res = await asyncio.wait_for(ask_gemini(vision_input), timeout=60.0)

                if gemini_res.get("status") == "error":
                    err = gemini_res.get("error", "")
                    if "429" in err or "quota" in err.lower():
                        raise Exception("Quota exhausted")
                    logger.error(f"[Daemon] Gemini error: {err}")
                    continue

                text_content = gemini_res.get("text", "")
                if text_content:
                    msg = f"📸 **Новое фото из Бангладеш**\n[Ссылка на фото]({url})\n\n**Описание:**\n{text_content}"
                    await self._safe_send_message(msg)

            except asyncio.TimeoutError:
                logger.warning("[Daemon] Gemini API timed out.")
                continue
