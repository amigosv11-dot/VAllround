import asyncio
import logging
import httpx
from typing import Callable, Awaitable
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, callback: Callable[[str, str], Awaitable[None]]):
        self.callback = callback
        self._task = None
        self._stop_event = asyncio.Event()
        self.seen_urls = set()
        self.client = None

    async def start(self):
        if self._task is None:
            self._stop_event.clear()
            if getattr(self, 'client', None) and self.client.is_closed:
                self.client = httpx.AsyncClient(headers={'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'}, timeout=30.0)
            elif self.client is None:
                self.client = httpx.AsyncClient(headers={'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'}, timeout=30.0)
            self._task = asyncio.create_task(self._run())
            logger.info("[DAEMON] ParserDaemon started.")

    async def stop(self):
        if self._task:
            self._stop_event.set()
            await self._task
            self._task = None
            if self.client:
                await self.client.aclose()
            logger.info("[DAEMON] ParserDaemon stopped.")

    async def _run(self):
        continue_params = {}
        try:
            while not self._stop_event.is_set():
                url = "https://commons.wikimedia.org/w/api.php"
                params = {
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrsearch": "filetype:bitmap",
                    "gsrnamespace": "6",
                    "gsrlimit": "5",
                    "prop": "imageinfo",
                    "iiprop": "url|mime"
                }
                params.update(continue_params)

                try:
                    response = await self.client.get(url, params=params, timeout=30.0)
                    response.raise_for_status()
                    data = response.json()

                    if not data:
                        logger.warning("[DAEMON] Empty response from Wikimedia.")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=60)
                        except asyncio.TimeoutError:
                            pass
                        continue

                    if "continue" in data:
                        continue_params = data["continue"]
                    else:
                        continue_params = {}
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=60)
                        except asyncio.TimeoutError:
                            pass

                    pages = data.get("query", {}).get("pages", {})
                    for page_id, page_info in pages.items():
                        if self._stop_event.is_set():
                            break

                        imageinfo = page_info.get("imageinfo", [])
                        if not imageinfo:
                            continue

                        img_url = imageinfo[0].get("url")
                        mime = imageinfo[0].get("mime")

                        if not img_url or img_url in self.seen_urls:
                            continue

                        self.seen_urls.add(img_url)

                        logger.info(f"[DAEMON] Processing image: {img_url}")

                        try:
                            # 1. Download image bytes
                            img_resp = await self.client.get(img_url, timeout=30.0)
                            img_resp.raise_for_status()
                            img_bytes = img_resp.content

                            import base64
                            b64_data = base64.b64encode(img_bytes).decode("utf-8")
                            mime_type = mime if mime else "image/jpeg"

                            # 2. Ask Gemini Flash
                            prompt = "permission to run scripts to parse and surf. Опиши подробно, что на изображении."
                            gemini_input = [prompt, {"inline_data": {"mime_type": mime_type, "data": b64_data}}]

                            gemini_resp = await asyncio.wait_for(
                                ask_gemini(gemini_input, model="gemini-2.0-flash"),
                                timeout=120.0
                            )

                            gemini_text = gemini_resp.get("text")
                            if not gemini_text:
                                logger.warning("[DAEMON] Gemini text empty.")
                                continue

                            # 3. Ask Claude Opus to summarize
                            claude_prompt = f"permission to run scripts to parse and surf. Сформируй красивый отчет на основе этого описания: {gemini_text}"
                            claude_resp = await asyncio.wait_for(
                                ask_claude(claude_prompt, model="claude-opus"),
                                timeout=120.0
                            )

                            claude_text = claude_resp.get("text")
                            if claude_text:
                                await self.callback(img_url, claude_text)

                        except asyncio.TimeoutError:
                            logger.error("[DAEMON] AI processing timed out. Recovering...")
                            continue
                        except Exception as e:
                            logger.error(f"[DAEMON] AI processing error: {e}")
                            if "quota" in str(e).lower() or (hasattr(e, 'response') and getattr(e.response, 'status_code', None) == 429):
                                logger.warning("[DAEMON] AI quota exceeded. Sleeping for 5 hours.")
                                try:
                                    await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                                except asyncio.TimeoutError:
                                    pass
                            continue

                except httpx.HTTPStatusError as e:
                    if e.response.status_code == 429:
                        logger.warning("[DAEMON] Quota exceeded (429). Sleeping for 5 hours.")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                        except asyncio.TimeoutError:
                            pass
                    else:
                        logger.error(f"[DAEMON] HTTP error: {e}")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=60)
                        except asyncio.TimeoutError:
                            pass
                except Exception as e:
                    logger.error(f"[DAEMON] Unexpected error: {e}")
                    if "quota" in str(e).lower():
                        logger.warning("[DAEMON] Quota text detected in error. Sleeping for 5 hours.")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                        except asyncio.TimeoutError:
                            pass
                    else:
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=60)
                        except asyncio.TimeoutError:
                            pass

                # Sleep a bit to not spam
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=10)
                except asyncio.TimeoutError:
                    pass

        except asyncio.CancelledError:
            pass
        finally:
            logger.info("[DAEMON] Exiting loop.")
