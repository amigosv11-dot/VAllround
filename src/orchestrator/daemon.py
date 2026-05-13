import asyncio
import logging
import httpx
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None
        self.seen_urls = set()
        self.gsroffset = 0
        self.client = httpx.AsyncClient(headers={"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"})

    async def _send_msg(self, text):
        try:
            await self.send_message_callback(text)
        except Exception as e:
            logger.error(f"Error sending message: {e}")

    def start(self):
        if self._task is None:
            if getattr(self, 'client', None) and self.client.is_closed:
                self.client = httpx.AsyncClient(headers={"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"})
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_loop())
            logger.info("Daemon started")

    async def stop(self):
        if self._task is not None:
            self._stop_event.set()
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
            logger.info("Daemon stopped")
            await self.client.aclose()

    async def _get_image_urls(self):
        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "generator": "search",
            "gsrsearch": "filetype:bitmap",
            "gsrnamespace": "6",
            "gsroffset": self.gsroffset,
            "prop": "imageinfo",
            "iiprop": "url",
            "format": "json"
        }
        try:
            res = await self.client.get(url, params=params, timeout=10)
            res.raise_for_status()
            data = res.json()
            if "continue" in data:
                self.gsroffset = data["continue"].get("gsroffset", self.gsroffset + 10)

            pages = data.get("query", {}).get("pages", {})
            urls = []
            allowed_exts = {".jpg", ".jpeg", ".png", ".webp"}
            for page in pages.values():
                imageinfo = page.get("imageinfo", [])
                if imageinfo:
                    img_url = imageinfo[0].get("url", "")
                    if any(img_url.lower().endswith(ext) for ext in allowed_exts):
                        urls.append(img_url)
            return urls
        except Exception as e:
            logger.error(f"Failed to fetch images: {e}")
            return []

    async def _run_loop(self):
        await self._send_msg("🟢 Парсинг запущен (Opus + Flash).")
        try:
            while not self._stop_event.is_set():
                urls = await self._get_image_urls()
                if not urls:
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=10)
                    except asyncio.TimeoutError:
                        pass
                    continue

                processed_any = False
                for url in urls:
                    if self._stop_event.is_set():
                        break
                    if url in self.seen_urls:
                        continue
                    self.seen_urls.add(url)

                    # Prompt gemini
                    try:
                        gemini_res = await asyncio.wait_for(
                            ask_gemini(f"Describe this image: {url}", model="gemini-2.0-flash"),
                            timeout=300
                        )
                        if not isinstance(gemini_res, dict):
                            gemini_res = {"status": "error", "error": "Invalid response type"}
                    except asyncio.TimeoutError:
                        gemini_res = {"status": "error", "error": "Timeout"}
                    except Exception as e:
                        gemini_res = {"status": "error", "error": str(e)}

                    # Prompt claude
                    try:
                        claude_res = await asyncio.wait_for(
                            ask_claude(f"Describe this image: {url}", model="claude-3-opus-20240229"),
                            timeout=300
                        )
                        if not isinstance(claude_res, dict):
                            claude_res = {"status": "error", "error": "Invalid response type"}
                    except asyncio.TimeoutError:
                        claude_res = {"status": "error", "error": "Timeout"}
                    except Exception as e:
                        claude_res = {"status": "error", "error": str(e)}

                    # Check quota
                    quota_exhausted = False
                    for res in (gemini_res, claude_res):
                        if res.get("status") == "error":
                            err = str(res.get("error", "")).lower()
                            if "429" in err or "quota" in err:
                                quota_exhausted = True
                                break

                    if quota_exhausted:
                        await self._send_msg("⏳ Квоты исчерпаны. Пауза 5 часов.")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                        except asyncio.TimeoutError:
                            pass
                        await self._send_msg("🔄 Возобновление работы после паузы.")
                        break # Break url loop, continue while

                    processed_any = True
                    # Sleep between items
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=5)
                    except asyncio.TimeoutError:
                        pass

                if not processed_any and not self._stop_event.is_set():
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=10)
                    except asyncio.TimeoutError:
                        pass
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error(f"Daemon loop error: {e}")
        finally:
            await self._send_msg("🔴 Парсинг остановлен.")
