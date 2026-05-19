import asyncio
import logging
import httpx
import base64
from typing import Callable, Any
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback: Callable[[str], Any]):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None
        self.seen_urls = set()
        self.client = None

    async def _send_msg(self, text: str):
        try:
            await self.send_message_callback(text)
        except Exception as e:
            logger.error(f"[Daemon] Error sending message: {e}")

    async def start(self):
        if self._task is None:
            self._stop_event.clear()

            if getattr(self, 'client', None) and self.client.is_closed:
                self.client = None

            if not self.client:
                self.client = httpx.AsyncClient(
                    headers={"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"},
                    timeout=30.0
                )

            self._task = asyncio.create_task(self._run_loop())
            logger.info("[Daemon] Started")
            await self._send_msg("🟢 Парсер запущен")

    async def stop(self):
        if self._task:
            self._stop_event.set()
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            except Exception as e:
                logger.error(f"[Daemon] Error during stop: {e}")
            self._task = None
            if self.client and not self.client.is_closed:
                await self.client.aclose()
            logger.info("[Daemon] Stopped")

    async def _run_loop(self):
        try:
            while not self._stop_event.is_set():
                quota_exhausted = False

                try:
                    # Query Wikimedia Commons
                    url = "https://commons.wikimedia.org/w/api.php"
                    params = {
                        "action": "query",
                        "generator": "search",
                        "gsrsearch": "filetype:bitmap",
                        "gsrnamespace": "6",
                        "prop": "imageinfo",
                        "iiprop": "url|ext",
                        "format": "json",
                        "gsrlimit": "10",
                        "gsroffset": str(len(self.seen_urls))
                    }

                    resp = await self.client.get(url, params=params)
                    resp.raise_for_status()
                    data = resp.json()

                    pages = data.get("query", {}).get("pages", {})
                    if not pages:
                        await asyncio.sleep(60)
                        continue

                    for page_id, page_data in pages.items():
                        if self._stop_event.is_set():
                            break

                        imageinfo = page_data.get("imageinfo", [{}])[0]
                        file_url = imageinfo.get("url")
                        ext = imageinfo.get("ext", "").lower()

                        if not file_url or file_url in self.seen_urls:
                            continue

                        self.seen_urls.add(file_url)

                        if ext not in ["jpg", "jpeg", "png", "webp"]:
                            continue

                        # Download image
                        img_resp = await self.client.get(file_url)
                        img_resp.raise_for_status()
                        img_bytes = img_resp.content
                        b64_data = base64.b64encode(img_bytes).decode("utf-8")

                        prompt = "Разрешаю запуск скриптов. Опиши это изображение детально."
                        gemini_input = [
                            {"text": prompt},
                            {"inline_data": {"mime_type": f"image/{'jpeg' if ext == 'jpg' else ext}", "data": b64_data}}
                        ]

                        try:
                            gemini_resp = await asyncio.wait_for(
                                ask_gemini(gemini_input, model="gemini-2.0-flash"),
                                timeout=300
                            )

                            # Handle different response types gracefully
                            if isinstance(gemini_resp, dict):
                                status = gemini_resp.get("status")
                                error_msg = gemini_resp.get("error", "")
                            elif isinstance(gemini_resp, str):
                                status = "ok"
                                error_msg = ""
                            else:
                                status = "error"
                                error_msg = "Unknown response type"

                            if status == "error" and ("429" in error_msg or "quota" in error_msg.lower()):
                                logger.warning("[Daemon] Gemini quota exhausted")
                                quota_exhausted = True
                                break

                        except asyncio.TimeoutError:
                            logger.warning("[Daemon] Gemini request timed out")

                        try:
                            claude_resp = await asyncio.wait_for(
                                ask_claude(prompt, model="claude-3-opus-20240229"),
                                timeout=300
                            )

                            if isinstance(claude_resp, dict):
                                status = claude_resp.get("status")
                                error_msg = claude_resp.get("error", "")
                            elif isinstance(claude_resp, str):
                                status = "ok"
                                error_msg = ""
                            else:
                                status = "error"
                                error_msg = "Unknown response type"

                            if status == "error" and ("429" in error_msg or "quota" in error_msg.lower()):
                                logger.warning("[Daemon] Claude quota exhausted")
                                quota_exhausted = True
                                break

                        except asyncio.TimeoutError:
                            logger.warning("[Daemon] Claude request timed out")

                except Exception as e:
                    logger.error(f"[Daemon] Error in main loop: {e}")
                    await asyncio.sleep(60)
                    continue

                if quota_exhausted:
                    await self._send_msg("⏳ Квоты исчерпаны, пауза 5 часов")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                    except asyncio.TimeoutError:
                        pass
                else:
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=10)
                    except asyncio.TimeoutError:
                        pass

        finally:
            await self._send_msg("🔴 Парсер остановлен")
