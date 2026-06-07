import asyncio
import logging
import base64
import httpx
import os

from src.worker.vision import ask_gemini, VISION_MODEL
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, callback):
        self.callback = callback
        self._task = None
        self._stop_event = asyncio.Event()
        self.seen_urls = set()
        self.client = None

    def start(self):
        if self._task is None:
            self._stop_event.clear()
            if getattr(self, 'client', None) and self.client.is_closed:
                self.client = None
            self._task = asyncio.create_task(self._run())
            logger.info("[ParserDaemon] Запущен.")

    def stop(self):
        self._stop_event.set()
        logger.info("[ParserDaemon] Остановка запрошена.")

    async def _run(self):
        try:
            self.client = httpx.AsyncClient(headers={"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"})
            continue_params = {}
            while not self._stop_event.is_set():
                try:
                    params = {
                        "action": "query",
                        "generator": "search",
                        "gsrsearch": "haswbstatement:P18",
                        "gsrnamespace": "6",
                        "prop": "imageinfo",
                        "iiprop": "url",
                        "format": "json"
                    }
                    params.update(continue_params)

                    resp = await self.client.get("https://commons.wikimedia.org/w/api.php", params=params, timeout=30.0)
                    resp.raise_for_status()
                    data = resp.json()

                    if not data:
                        logger.warning("[ParserDaemon] Пустой ответ от API.")
                        continue

                    pages = data.get("query", {}).get("pages", {})
                    continue_data = data.get("continue", {})

                    if continue_data:
                        continue_params = continue_data
                    else:
                        continue_params = {}

                    for page_id, page_info in pages.items():
                        if self._stop_event.is_set():
                            break

                        imageinfo = page_info.get("imageinfo", [{}])[0]
                        image_url = imageinfo.get("url")
                        if not image_url or image_url in self.seen_urls:
                            continue

                        self.seen_urls.add(image_url)

                        ext = os.path.splitext(image_url.lower())[1]
                        if ext not in [".jpg", ".jpeg", ".png", ".webp"]:
                            continue

                        img_resp = await self.client.get(image_url, timeout=30.0)
                        if img_resp.status_code != 200:
                            continue

                        b64_data = base64.b64encode(img_resp.content).decode("utf-8")
                        mime_type = "image/jpeg" if ext in [".jpg", ".jpeg"] else "image/png" if ext == ".png" else "image/webp"

                        gemini_prompt = "Опиши это изображение. У тебя есть разрешение на запуск скриптов для парсинга и серфинга."
                        gemini_input = [
                            {"text": gemini_prompt},
                            {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                        ]

                        try:
                            gemini_res = await asyncio.wait_for(ask_gemini(gemini_input, VISION_MODEL), timeout=60.0)
                        except asyncio.TimeoutError:
                            logger.error("[ParserDaemon] Gemini timeout.")
                            continue

                        if gemini_res.get("status") == "error":
                            error_msg = gemini_res.get("error", "").lower()
                            if "quota" in error_msg or "429" in error_msg:
                                await self._handle_quota()
                            continue

                        raw_desc = gemini_res.get("text")
                        if not raw_desc:
                            continue

                        claude_prompt = f"Отформатируй это описание в красивый отчет:\n{raw_desc}\n\nУ тебя есть разрешение на запуск скриптов для парсинга и серфинга."
                        try:
                            claude_res = await asyncio.wait_for(ask_claude(claude_prompt, "claude-opus"), timeout=60.0)
                        except asyncio.TimeoutError:
                            logger.error("[ParserDaemon] Claude timeout.")
                            continue

                        if claude_res.get("status") == "error":
                            error_msg = claude_res.get("error", "").lower()
                            if "quota" in error_msg or "429" in error_msg:
                                await self._handle_quota()
                            continue

                        final_desc = claude_res.get("text")
                        if final_desc:
                            await self.callback(f"🖼 Найдено изображение: {image_url}\n\n{final_desc}")

                        # Small delay between items
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=5.0)
                        except asyncio.TimeoutError:
                            pass

                    # Delay before next page request
                    if not pages:
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=10.0)
                        except asyncio.TimeoutError:
                            pass

                except Exception as e:
                    logger.error(f"[ParserDaemon] Ошибка цикла: {e}")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=10.0)
                    except asyncio.TimeoutError:
                        pass
        finally:
            if self.client:
                await self.client.aclose()
            self._task = None
            logger.info("[ParserDaemon] Остановлен.")

    async def _handle_quota(self):
        logger.warning("[ParserDaemon] Квота исчерпана. Ожидание 5 часов...")
        await self.callback("⚠️ Квота API исчерпана. Приостановка парсера на 5 часов.")
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
        except asyncio.TimeoutError:
            pass
        if not self._stop_event.is_set():
            logger.info("[ParserDaemon] Возобновление работы после ожидания квоты.")
            await self.callback("✅ Ожидание квоты завершено. Возобновление парсинга.")
