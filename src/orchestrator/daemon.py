import asyncio
import logging
import httpx
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini, VISION_MODEL

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None
        self.seen_urls = set()
        self.client = None

    async def _safe_send_message(self, text):
        try:
            await self.send_message_callback(text)
        except Exception as e:
            logger.error(f"Failed to send message: {e}")

    def start(self):
        if self._task is None:
            self._stop_event.clear()
            if getattr(self, 'client', None) and self.client.is_closed:
                self.client = None
            if not self.client:
                self.client = httpx.AsyncClient(timeout=30.0)
            self._task = asyncio.create_task(self._loop())

    def stop(self):
        self._stop_event.set()
        if self._task:
            self._task.cancel()

    async def _loop(self):
        gsroffset = 0
        try:
            while not self._stop_event.is_set():
                try:
                    await self._safe_send_message("Starting parsing cycle...")
                    # Fetch from Wikimedia Commons
                    url = "https://commons.wikimedia.org/w/api.php"
                    params = {
                        "action": "query",
                        "generator": "search",
                        "gsrsearch": "filetype:bitmap",
                        "gsrnamespace": "6",
                        "gsrlimit": "10",
                        "gsroffset": str(gsroffset),
                        "prop": "imageinfo",
                        "iiprop": "url",
                        "format": "json"
                    }
                    headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}

                    try:
                        resp = await self.client.get(url, params=params, headers=headers)
                        resp.raise_for_status()
                        data = resp.json()
                    except Exception as e:
                        logger.error(f"Error fetching from Wikimedia: {e}")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=60)
                        except asyncio.TimeoutError:
                            pass
                        continue

                    pages = data.get("query", {}).get("pages", {})
                    if not pages:
                        gsroffset = 0 # reset if no results
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=60)
                        except asyncio.TimeoutError:
                            pass
                        continue

                    gsroffset += 10
                    quota_exhausted = False

                    for page_id, page_info in pages.items():
                        if self._stop_event.is_set():
                            break

                        image_info = page_info.get("imageinfo", [{}])[0]
                        image_url = image_info.get("url")

                        if not image_url or image_url in self.seen_urls:
                            try:
                                await asyncio.wait_for(self._stop_event.wait(), timeout=1)
                            except asyncio.TimeoutError:
                                pass
                            continue

                        self.seen_urls.add(image_url)

                        # Validate extension
                        ext = image_url.lower().split(".")[-1]
                        if ext not in ["jpg", "jpeg", "png", "webp"]:
                            try:
                                await asyncio.wait_for(self._stop_event.wait(), timeout=1)
                            except asyncio.TimeoutError:
                                pass
                            continue

                        # Ask Claude Opus
                        claude_prompt = f"Опиши это изображение: {image_url}"
                        try:
                            claude_resp = await asyncio.wait_for(ask_claude(claude_prompt, model="claude-3-opus-20240229"), timeout=300)
                        except asyncio.TimeoutError:
                            logger.error("Claude request timed out")
                            claude_resp = {"status": "error", "error": "timeout"}
                        except Exception as e:
                            logger.error(f"Claude request error: {e}")
                            claude_resp = {"status": "error", "error": str(e)}

                        if isinstance(claude_resp, str):
                            claude_resp = {"status": "ok", "text": claude_resp}

                        # Ask Gemini Flash
                        gemini_prompt = f"Проанализируй изображение по ссылке: {image_url}"
                        try:
                            gemini_resp = await asyncio.wait_for(ask_gemini(gemini_prompt, model=VISION_MODEL), timeout=300)
                        except asyncio.TimeoutError:
                            logger.error("Gemini request timed out")
                            gemini_resp = {"status": "error", "error": "timeout"}
                        except Exception as e:
                            logger.error(f"Gemini request error: {e}")
                            gemini_resp = {"status": "error", "error": str(e)}

                        if isinstance(gemini_resp, str):
                            gemini_resp = {"status": "ok", "text": gemini_resp}

                        # Check quotas
                        def is_quota_exhausted(resp):
                            err = str(resp.get("error", "")).lower()
                            if "429" in err or "quota" in err:
                                return True
                            return False

                        if is_quota_exhausted(claude_resp) or is_quota_exhausted(gemini_resp):
                            quota_exhausted = True
                            await self._safe_send_message("API Quota exhausted. Sleeping for 5 hours.")
                            break

                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=5)
                        except asyncio.TimeoutError:
                            pass

                    if quota_exhausted:
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                        except asyncio.TimeoutError:
                            pass

                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    logger.error(f"Daemon loop error: {e}")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=60)
                    except asyncio.TimeoutError:
                        pass

        finally:
            self._task = None
            if self.client:
                await self.client.aclose()
            await self._safe_send_message("ParserDaemon stopped.")
