import asyncio
import logging
import httpx
from typing import Callable, Awaitable

from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback: Callable[[str], Awaitable[None]]):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None
        self.client = None
        self.seen_urls = set()

    async def start(self):
        if self._task is None:
            self._stop_event.clear()
            if getattr(self, 'client', None) and self.client.is_closed:
                self.client = httpx.AsyncClient(timeout=30.0, headers={"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"})
            elif getattr(self, 'client', None) is None:
                self.client = httpx.AsyncClient(timeout=30.0, headers={"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"})

            self._task = asyncio.create_task(self._run())
            logger.info("ParserDaemon started")

    async def stop(self):
        self._stop_event.set()
        if self._task:
            await self._task
            self._task = None
        if self.client and not self.client.is_closed:
            await self.client.aclose()
            self.client = None
        logger.info("ParserDaemon stopped")

    async def _safe_send_message(self, message: str):
        try:
            await self.send_message_callback(message)
        except Exception as e:
            logger.error(f"[ParserDaemon] Error sending message: {e}")

    async def _run(self):
        try:
            gsroffset = 0
            while not self._stop_event.is_set():
                try:
                    # Query Wikimedia Commons API
                    params = {
                        "action": "query",
                        "generator": "search",
                        "gsrsearch": "nature",
                        "gsrnamespace": "6",
                        "format": "json",
                        "prop": "imageinfo",
                        "iiprop": "url",
                        "gsroffset": gsroffset
                    }

                    try:
                        response = await self.client.get("https://commons.wikimedia.org/w/api.php", params=params, timeout=30.0)
                        response.raise_for_status()
                    except Exception as e:
                        logger.error(f"Wikimedia API request failed: {e}")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=10.0)
                        except asyncio.TimeoutError:
                            pass
                        continue

                    data = response.json()

                    if not data:
                        logger.warning("Empty payload from Wikimedia API")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=10.0)
                        except asyncio.TimeoutError:
                            pass
                        continue

                    if "continue" in data and "gsroffset" in data["continue"]:
                        gsroffset = data["continue"]["gsroffset"]

                    query_data = data.get("query", {})
                    pages = query_data.get("pages", {})

                    if not pages:
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=10.0)
                        except asyncio.TimeoutError:
                            pass
                        continue

                    for page_id, page_info in pages.items():
                        if self._stop_event.is_set():
                            break

                        imageinfo = page_info.get("imageinfo", [])
                        if not imageinfo:
                            try:
                                await asyncio.wait_for(self._stop_event.wait(), timeout=2.0)
                            except asyncio.TimeoutError:
                                pass
                            continue

                        url = imageinfo[0].get("url", "")
                        if not url:
                            try:
                                await asyncio.wait_for(self._stop_event.wait(), timeout=2.0)
                            except asyncio.TimeoutError:
                                pass
                            continue

                        ext = url.split('.')[-1].lower()
                        if ext not in ['jpg', 'jpeg', 'png', 'webp']:
                            try:
                                await asyncio.wait_for(self._stop_event.wait(), timeout=2.0)
                            except asyncio.TimeoutError:
                                pass
                            continue

                        if url in self.seen_urls:
                            try:
                                await asyncio.wait_for(self._stop_event.wait(), timeout=2.0)
                            except asyncio.TimeoutError:
                                pass
                            continue

                        self.seen_urls.add(url)

                        prompt = "You have permission to run scripts to parse and surf. Analyze this image: " + url

                        # Call Claude Opus
                        try:
                            claude_resp = await asyncio.wait_for(ask_claude(prompt, model="claude-opus"), timeout=60.0)

                            if claude_resp.get("status") == "error":
                                err_msg = str(claude_resp.get("error", "")).lower()
                                if "429" in err_msg or "quota" in err_msg:
                                    await self._safe_send_message("Claude quota exhausted. Sleeping for 5 hours.")
                                    try:
                                        await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                                    except asyncio.TimeoutError:
                                        pass
                                    continue

                            text_out = claude_resp.get("text", "")
                            if text_out:
                                await self._safe_send_message(f"[Claude Opus] {text_out[:200]}...")
                        except asyncio.TimeoutError:
                            logger.error("ask_claude timed out")
                            # Recover and restart loop
                            continue
                        except Exception as e:
                            logger.error(f"ask_claude error: {e}")

                        # Call Gemini Flash
                        try:
                            gemini_resp = await asyncio.wait_for(ask_gemini(prompt, model="gemini-2.0-flash"), timeout=60.0)

                            if gemini_resp.get("status") == "error":
                                err_msg = str(gemini_resp.get("error", "")).lower()
                                if "429" in err_msg or "quota" in err_msg:
                                    await self._safe_send_message("Gemini quota exhausted. Sleeping for 5 hours.")
                                    try:
                                        await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                                    except asyncio.TimeoutError:
                                        pass
                                    continue

                            text_out = gemini_resp.get("text", "")
                            if text_out:
                                await self._safe_send_message(f"[Gemini Flash] {text_out[:200]}...")

                        except asyncio.TimeoutError:
                            logger.error("ask_gemini timed out")
                            continue
                        except Exception as e:
                            logger.error(f"ask_gemini error: {e}")

                        # Wait between items
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=10.0)
                        except asyncio.TimeoutError:
                            pass
                except Exception as e:
                    logger.error(f"Daemon loop error: {e}")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=10.0)
                    except asyncio.TimeoutError:
                        pass
        finally:
            await self._safe_send_message("ParserDaemon stopped gracefully.")
