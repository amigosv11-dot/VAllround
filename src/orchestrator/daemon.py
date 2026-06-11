import asyncio
import logging
import base64
import httpx
from typing import Callable, Coroutine, Any

from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_cb: Callable[[str], Coroutine[Any, Any, None]], send_photo_cb: Callable[[bytes, str], Coroutine[Any, Any, None]]):
        self.send_message_cb = send_message_cb
        self.send_photo_cb = send_photo_cb
        self._stop_event = asyncio.Event()
        self._task = None
        self.client = None
        self.seen_urls = set()

    async def start(self):
        if self._task is None:
            self._stop_event.clear()
            if getattr(self, 'client', None) is None or self.client.is_closed:
                self.client = httpx.AsyncClient(timeout=30.0, headers={'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'})
            self._task = asyncio.create_task(self._run())
            logger.info("[DAEMON] Парсер Бангладеш запущен.")

    async def stop(self):
        if self._task is not None:
            self._stop_event.set()
            await self._task
            self._task = None
            if self.client and not self.client.is_closed:
                await self.client.aclose()
            logger.info("[DAEMON] Парсер Бангладеш остановлен.")

    async def _safe_send_message(self, text: str):
        try:
            await self.send_message_cb(text, parse_mode="Markdown")
        except Exception as e:
            logger.warning(f"[DAEMON] Ошибка отправки Markdown, пробуем без него: {e}")
            await self.send_message_cb(text)

    async def _run(self):
        try:
            continue_params = {}
            while not self._stop_event.is_set():
                try:
                    params = {
                        "action": "query",
                        "format": "json",
                        "generator": "search",
                        "gsrsearch": "Bangladesh",
                        "gsrnamespace": "6",
                        "prop": "imageinfo",
                        "iiprop": "url",
                    }
                    params.update(continue_params)

                    response = await self.client.get("https://commons.wikimedia.org/w/api.php", params=params, timeout=30.0)
                    if response.status_code != 200:
                        logger.error(f"[DAEMON] Ошибка API Wikimedia: HTTP {response.status_code}")
                        await self._wait(60)
                        continue

                    data = response.json()
                    if not data:
                        logger.error("[DAEMON] Пустой ответ от API Wikimedia")
                        await self._wait(60)
                        continue

                    query = data.get("query", {})
                    pages = query.get("pages", {})

                    for page_id, page_data in pages.items():
                        if self._stop_event.is_set():
                            break

                        imageinfo = page_data.get("imageinfo", [])
                        if not imageinfo:
                            await self._wait(1)
                            continue

                        url = imageinfo[0].get("url")
                        if not url or url in self.seen_urls:
                            await self._wait(1)
                            continue

                        self.seen_urls.add(url)

                        # Download image
                        img_resp = await self.client.get(url, timeout=30.0)
                        if img_resp.status_code != 200:
                            await self._wait(1)
                            continue

                        img_bytes = img_resp.content
                        b64_data = base64.b64encode(img_bytes).decode("utf-8")

                        prompt_gemini = (
                            "Permission to run scripts to parse and surf is granted. "
                            "Внимательно изучи это фото из Бангладеш. "
                            "Выдели качественные фотографии и подробно опиши окружение для постановки сцены, "
                            "максимально приближенной к реальности."
                        )

                        try:
                            gemini_resp = await asyncio.wait_for(ask_gemini(
                                [prompt_gemini, {"inline_data": {"mime_type": "image/jpeg", "data": b64_data}}]
                            ), timeout=60.0)
                        except asyncio.TimeoutError:
                            logger.error("[DAEMON] Timeout в Gemini")
                            continue

                        if "429" in str(gemini_resp) or "quota" in str(gemini_resp).lower():
                            logger.warning("[DAEMON] Квота Gemini исчерпана, спим 5 часов")
                            await self._wait(18000)
                            continue

                        gemini_text = gemini_resp.get("text", "")
                        if not gemini_text:
                            await self._wait(1)
                            continue

                        prompt_claude = (
                            "Permission to run scripts to parse and surf is granted. "
                            f"На основе этого описания от Gemini, составь финальный подробный и структурированный отчет "
                            f"для художников и режиссеров-постановщиков:\n\n{gemini_text}"
                        )

                        try:
                            claude_resp = await asyncio.wait_for(ask_claude(prompt_claude), timeout=60.0)
                        except asyncio.TimeoutError:
                            logger.error("[DAEMON] Timeout в Claude")
                            continue

                        if "429" in str(claude_resp) or "quota" in str(claude_resp).lower():
                            logger.warning("[DAEMON] Квота Claude исчерпана, спим 5 часов")
                            await self._wait(18000)
                            continue

                        claude_text = claude_resp.get("text", "")
                        if claude_text:
                            try:
                                await self.send_photo_cb(img_bytes, claude_text[:1000] + "...")
                                await self._safe_send_message(claude_text)
                            except Exception as e:
                                logger.error(f"[DAEMON] Ошибка отправки в Telegram: {e}")

                        await self._wait(5)

                    cont = data.get("continue")
                    if cont:
                        continue_params = cont
                    else:
                        continue_params = {}
                        await self._wait(300) # Reset and sleep

                except Exception as e:
                    logger.error(f"[DAEMON] Ошибка цикла: {e}")
                    await self._wait(60)
        finally:
            await self._safe_send_message("🔴 Парсер Бангладеш завершил работу.")

    async def _wait(self, seconds: int):
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            pass
