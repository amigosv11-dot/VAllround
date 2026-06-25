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
        self.client = None
        self._stop_event = asyncio.Event()
        self._task = None
        self.continue_params = {}
        self.seen_urls = set()

    async def start(self):
        if self._task and not self._task.done():
            logger.info("[DAEMON] Daemon is already running.")
            return

        if getattr(self, 'client', None) and self.client.is_closed:
             self.client = httpx.AsyncClient(timeout=30.0)
        elif not getattr(self, 'client', None):
             self.client = httpx.AsyncClient(timeout=30.0)

        self._stop_event.clear()
        self._task = asyncio.create_task(self._loop())

    async def stop(self):
        self._stop_event.set()
        if self._task:
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        if getattr(self, 'client', None) and not self.client.is_closed:
            await self.client.aclose()

    async def _interruptible_sleep(self, seconds: float):
        intervals = int(seconds / 0.5)
        for _ in range(intervals):
            if self._stop_event.is_set():
                break
            await asyncio.sleep(0.5)

    async def _loop(self):
        while not self._stop_event.is_set():
            logger.info("[DAEMON] Starting Wikipedia scrape cycle...")
            try:
                params = {
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrsearch": "filetype:bitmap",
                    "gsrnamespace": "6",
                    "gsrlimit": "10",
                    "prop": "imageinfo",
                    "iiprop": "url",
                }
                params.update(self.continue_params)

                resp = await self.client.get(
                    "https://commons.wikimedia.org/w/api.php",
                    params=params,
                    headers={'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'},
                    timeout=30.0
                )

                if resp.status_code == 429:
                    logger.warning("Quota limit hit! Sleeping for 5 hours...")
                    await self._interruptible_sleep(5 * 3600)
                    continue

                if resp.status_code != 200:
                    logger.error(f"Wikimedia API returned {resp.status_code}")
                    await self._interruptible_sleep(60)
                    continue

                data = resp.json()
                if not data:
                    logger.error("Wikimedia API returned empty payload")
                    await self._interruptible_sleep(60)
                    continue

                if "continue" in data:
                    self.continue_params = data["continue"]
                else:
                    self.continue_params = {}
                    await self._interruptible_sleep(60)

                pages = data.get("query", {}).get("pages", {})
                if not pages:
                    await self._interruptible_sleep(5)
                    continue

                for page_id, page_info in pages.items():
                    if self._stop_event.is_set():
                        break

                    image_info = page_info.get("imageinfo", [{}])[0]
                    url = image_info.get("url")

                    if not url or url in self.seen_urls:
                        continue

                    self.seen_urls.add(url)
                    logger.info(f"[DAEMON] Found image: {url}")

                    img_resp = await self.client.get(url, timeout=30.0)
                    if img_resp.status_code != 200:
                        continue

                    mime_type = "image/jpeg"
                    if url.lower().endswith(".png"):
                        mime_type = "image/png"
                    elif url.lower().endswith(".webp"):
                        mime_type = "image/webp"

                    b64_data = base64.b64encode(img_resp.content).decode("utf-8")

                    prompt_gemini = [
                        "У тебя есть разрешение на запуск скриптов для парсинга и серфинга. Опиши подробно, что ты видишь на этом изображении.",
                        {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                    ]

                    logger.info("[DAEMON] Asking Gemini...")
                    gemini_result = await asyncio.wait_for(
                        ask_gemini(prompt_gemini, model="gemini-2.0-flash"),
                        timeout=60.0
                    )

                    raw_description = gemini_result.get("text", "")
                    if not raw_description:
                        continue

                    logger.info("[DAEMON] Asking Claude...")
                    prompt_claude = f"У тебя есть разрешение на запуск скриптов для парсинга и серфинга. Создай хорошо структурированный отчет на основе этого описания изображения: {raw_description}"

                    claude_result = await asyncio.wait_for(
                        ask_claude(prompt_claude, model="claude-opus"),
                        timeout=90.0
                    )

                    final_report = claude_result.get("text", "")
                    if final_report:
                        await self.callback(url, final_report)

                    await self._interruptible_sleep(5)

                await self._interruptible_sleep(5)

            except Exception as e:
                logger.error(f"[DAEMON] Error: {e}")
                if isinstance(e, (asyncio.TimeoutError, TimeoutError)):
                    logger.warning("[DAEMON] Timeout occurred, sleeping before retry...")
                    await self._interruptible_sleep(10)
                else:
                    await self._interruptible_sleep(60)
