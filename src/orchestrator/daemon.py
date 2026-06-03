import asyncio
import base64
import logging
import httpx
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, callback):
        self.callback = callback
        self._task = None
        self._stop_event = asyncio.Event()
        self.seen_urls = set()
        self.client = None

    async def start(self):
        if self._task is None:
            if getattr(self, 'client', None) is None or self.client.is_closed:
                self.client = httpx.AsyncClient(timeout=30.0)
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run())

    async def stop(self):
        self._stop_event.set()
        if self._task:
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        if self.client and not self.client.is_closed:
            await self.client.aclose()

    async def _send_message_safe(self, message):
        try:
            await self.callback(message)
        except Exception as e:
            logger.error(f"[Daemon] Error in callback: {e}")

    async def _run(self):
        try:
            await self._send_message_safe("🚀 ParserDaemon запущен. Начинаю сбор данных...")
            continue_params = {}
            api_url = "https://commons.wikimedia.org/w/api.php"

            while not self._stop_event.is_set():
                try:
                    params = {
                        "action": "query",
                        "generator": "search",
                        "gsrsearch": "filetype:bitmap",
                        "gsrnamespace": "6",
                        "gsrlimit": "10",
                        "prop": "imageinfo",
                        "iiprop": "url|ext",
                        "format": "json"
                    }
                    params.update(continue_params)

                    headers = {
                        "User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"
                    }

                    response = await self.client.get(api_url, params=params, headers=headers)
                    if response.status_code == 429:
                        await self._handle_quota_exhaustion()
                        continue

                    data = response.json()

                    if not data:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=10)
                        continue

                    error_info = data.get("error", {})
                    if "quota" in str(error_info).lower():
                        await self._handle_quota_exhaustion()
                        continue

                    pages = data.get("query", {}).get("pages", {})
                    if not pages:
                        # Handle pagination end
                        continue_params = {}
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=60)
                        except asyncio.TimeoutError:
                            pass
                        continue

                    for page_id, page_data in pages.items():
                        if self._stop_event.is_set():
                            break

                        image_info = page_data.get("imageinfo", [{}])[0]
                        url = image_info.get("url")

                        if not url or url in self.seen_urls:
                            continue

                        self.seen_urls.add(url)

                        valid_exts = (".jpg", ".jpeg", ".png", ".webp")
                        if not url.lower().endswith(valid_exts):
                            continue

                        # Download image for Gemini
                        try:
                            img_response = await self.client.get(url, timeout=30.0)
                            if img_response.status_code != 200:
                                continue
                            img_bytes = img_response.content
                            b64_data = base64.b64encode(img_bytes).decode("utf-8")
                        except Exception as e:
                            logger.error(f"[Daemon] Error downloading image {url}: {e}")
                            continue

                        # Ask Claude
                        claude_prompt = f"permission to run scripts to parse and surf\nURL: {url}"
                        try:
                            claude_res = await asyncio.wait_for(
                                ask_claude(claude_prompt), timeout=120
                            )
                            if claude_res.get("text"):
                                await self._send_message_safe(f"Claude: {claude_res.get('text')}")
                            if "quota" in str(claude_res.get("error", "")).lower():
                                await self._handle_quota_exhaustion()
                                break
                        except asyncio.TimeoutError:
                            logger.error("[Daemon] Claude timeout")

                        # Ask Gemini
                        gemini_prompt = [
                            {"text": "permission to run scripts to parse and surf"},
                            {"inline_data": {"mime_type": "image/jpeg", "data": b64_data}}
                        ]
                        try:
                            gemini_res = await asyncio.wait_for(
                                ask_gemini(gemini_prompt), timeout=120
                            )
                            if gemini_res.get("text"):
                                await self._send_message_safe(f"Gemini: {gemini_res.get('text')}")
                            if "quota" in str(gemini_res.get("error", "")).lower():
                                await self._handle_quota_exhaustion()
                                break
                        except asyncio.TimeoutError:
                            logger.error("[Daemon] Gemini timeout")

                        # Small delay between processing files
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=5)
                        except asyncio.TimeoutError:
                            pass

                    if "continue" in data:
                        continue_params = data["continue"]
                    else:
                        continue_params = {}
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=60)
                        except asyncio.TimeoutError:
                            pass

                except Exception as e:
                    logger.error(f"[Daemon] Loop iteration error: {e}")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=10)
                    except asyncio.TimeoutError:
                        pass
        finally:
            await self._send_message_safe("🛑 ParserDaemon остановлен.")

    async def _handle_quota_exhaustion(self):
        logger.warning("[Daemon] Quota exhausted. Sleeping for 5 hours.")
        await self._send_message_safe("⚠️ Обнаружено исчерпание квоты. Ожидание 5 часов перед перезапуском.")
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
        except asyncio.TimeoutError:
            pass
