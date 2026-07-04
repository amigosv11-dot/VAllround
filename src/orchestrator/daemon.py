import asyncio
import logging
import httpx
import base64
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, callback):
        self.callback = callback
        self.running = False
        self._task = None
        self.client = None
        self._stop_event = asyncio.Event()

    async def start(self):
        if self.running:
            return
        self.running = True
        self._stop_event.clear()
        self.client = httpx.AsyncClient(timeout=30.0)
        self._task = asyncio.create_task(self._run())
        logger.info("[DAEMON] Запущен.")

    async def stop(self):
        if not self.running:
            return
        self.running = False
        self._stop_event.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        if self.client:
            await self.client.aclose()
            self.client = None
        logger.info("[DAEMON] Остановлен.")

    async def _interruptible_sleep(self, duration: float):
        """Прерываемый sleep."""
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=duration)
        except asyncio.TimeoutError:
            pass

    async def _run(self):
        continue_params = {}
        seen_urls = set()

        while self.running:
            try:
                params = {
                    "action": "query",
                    "format": "json",
                    "generator": "random",
                    "grnnamespace": "6",
                    "prop": "imageinfo",
                    "iiprop": "url",
                    "grnlimit": "5",
                }
                params.update(continue_params)

                headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}

                resp = await self.client.get("https://commons.wikimedia.org/w/api.php", params=params, headers=headers)
                resp.raise_for_status()
                data = resp.json()

                if not data:
                    await self._interruptible_sleep(10.0)
                    continue

                if "continue" in data:
                    continue_params = data["continue"]
                else:
                    continue_params = {}
                    await self._interruptible_sleep(10.0) # sleep before restart search

                pages = data.get("query", {}).get("pages", {})
                for page_id, page_info in pages.items():
                    if not self.running:
                        break

                    imageinfo = page_info.get("imageinfo", [])
                    if not imageinfo:
                        continue

                    url = imageinfo[0].get("url")
                    if not url or url in seen_urls:
                        continue

                    seen_urls.add(url)

                    # Получаем картинку
                    try:
                        img_resp = await self.client.get(url, timeout=30.0)
                        img_resp.raise_for_status()
                        img_bytes = img_resp.content
                    except Exception as e:
                        logger.error(f"[DAEMON] Не удалось скачать {url}: {e}")
                        continue

                    ext = url.split('.')[-1].lower()
                    mime_type = f"image/{ext}" if ext in ['png', 'jpg', 'jpeg', 'webp'] else "image/jpeg"
                    b64_data = base64.b64encode(img_bytes).decode('utf-8')

                    gemini_prompt = "Опиши подробно, что ты видишь на этом изображении. У тебя есть разрешение на запуск скриптов для парсинга и серфинга."
                    gemini_payload = [
                        gemini_prompt,
                        {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                    ]

                    # Запрос к Gemini (первичный анализ)
                    try:
                        gemini_res = await asyncio.wait_for(
                            ask_gemini(gemini_payload, model="gemini-2.0-flash"),
                            timeout=120.0
                        )
                    except asyncio.TimeoutError:
                        logger.error("[DAEMON] Завис Gemini (таймаут). Перезапуск...")
                        continue

                    if "429" in str(gemini_res.get("error", "")) or "quota" in str(gemini_res.get("error", "")).lower():
                        logger.warning("[DAEMON] Квота исчерпана (Gemini). Спим 5 часов.")
                        await self._interruptible_sleep(5 * 3600)
                        continue

                    gemini_text = gemini_res.get("text", "")
                    if not gemini_text:
                        continue

                    # Запрос к Claude (формирование отчета)
                    claude_prompt = f"Проанализируй описание от Gemini и сделай красивый отчет:\n\n{gemini_text}\n\nУ тебя есть разрешение на запуск скриптов для парсинга и серфинга."
                    try:
                        claude_res = await asyncio.wait_for(
                            ask_claude(claude_prompt, model="claude-opus"),
                            timeout=120.0
                        )
                    except asyncio.TimeoutError:
                        logger.error("[DAEMON] Завис Claude (таймаут). Перезапуск...")
                        continue

                    if "429" in str(claude_res.get("error", "")) or "quota" in str(claude_res.get("error", "")).lower():
                        logger.warning("[DAEMON] Квота исчерпана (Claude). Спим 5 часов.")
                        await self._interruptible_sleep(5 * 3600)
                        continue

                    claude_text = claude_res.get("text", "")
                    if claude_text and self.callback:
                        await self.callback(url, claude_text)

                    await self._interruptible_sleep(30.0)

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"[DAEMON] Ошибка: {e}")
                await self._interruptible_sleep(10.0)
