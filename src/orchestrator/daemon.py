import asyncio
import logging
import httpx
from typing import Callable, Coroutine, Any, Optional

from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback: Optional[Callable[[str], Coroutine[Any, Any, None]]] = None):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task: Optional[asyncio.Task] = None
        self.seen_urls = set()
        self.client: Optional[httpx.AsyncClient] = None

    async def _safe_send_message(self, text: str):
        if self.send_message_callback:
            try:
                await self.send_message_callback(text)
            except Exception as e:
                logger.error(f"[Daemon] Error sending message: {e}")

    async def _run_loop(self):
        # We use a try...finally block so we can ensure cleanup and shutdown
        try:
            while not self._stop_event.is_set():
                if self.client is None or getattr(self.client, "is_closed", False):
                    self.client = httpx.AsyncClient(timeout=30.0)

                try:
                    # Query Wikimedia Commons API for files
                    url = "https://commons.wikimedia.org/w/api.php"
                    params = {
                        "action": "query",
                        "generator": "search",
                        "gsrsearch": "filetype:bitmap", # looking for images basically
                        "gsrnamespace": "6",
                        "format": "json",
                        "prop": "imageinfo",
                        "iiprop": "url"
                    }
                    headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}

                    response = await self.client.get(url, params=params, headers=headers, timeout=30.0)
                    response.raise_for_status()
                    data = response.json()

                    if not data:
                        logger.warning("Empty response from Wikimedia API.")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=60.0)
                        except asyncio.TimeoutError:
                            pass
                        continue

                    pages = data.get("query", {}).get("pages", {})
                    for page_id, page_data in pages.items():
                        if self._stop_event.is_set():
                            break

                        imageinfo = page_data.get("imageinfo", [])
                        if not imageinfo:
                            continue

                        file_url = imageinfo[0].get("url")

                        # Process supported formats
                        if file_url and any(file_url.lower().endswith(ext) for ext in [".jpg", ".jpeg", ".png", ".webp"]):
                            if file_url in self.seen_urls:
                                continue
                            self.seen_urls.add(file_url)

                            prompt = f"Parse and surf this image url: {file_url}. You have permission to run scripts to parse and surf."

                            # Call Claude
                            try:
                                claude_resp = await asyncio.wait_for(
                                    ask_claude(prompt, model="claude-3-opus-20240229"),
                                    timeout=90.0
                                )
                                text = claude_resp.get("text", "")
                                error = claude_resp.get("error", "")

                                if claude_resp.get("status") == "error":
                                    if "429" in error or "quota" in error.lower():
                                        logger.warning("Claude quota exhausted. Sleeping for 5 hours.")
                                        await self._safe_send_message("Claude quota exhausted. Sleeping for 5 hours.")
                                        try:
                                            await asyncio.wait_for(self._stop_event.wait(), timeout=18000.0)
                                        except asyncio.TimeoutError:
                                            pass
                                        break # restart loop (which will fetch new items)
                                elif text:
                                    logger.info(f"Claude output: {text[:100]}...")
                            except asyncio.TimeoutError:
                                logger.error("Claude request timed out.")

                            # Call Gemini
                            try:
                                gemini_resp = await asyncio.wait_for(
                                    ask_gemini(prompt, model="gemini-2.0-flash"),
                                    timeout=90.0
                                )
                                text = gemini_resp.get("text", "")
                                error = gemini_resp.get("error", "")

                                if gemini_resp.get("status") == "error":
                                    if "429" in error or "quota" in error.lower():
                                        logger.warning("Gemini quota exhausted. Sleeping for 5 hours.")
                                        await self._safe_send_message("Gemini quota exhausted. Sleeping for 5 hours.")
                                        try:
                                            await asyncio.wait_for(self._stop_event.wait(), timeout=18000.0)
                                        except asyncio.TimeoutError:
                                            pass
                                        break # restart loop
                                elif text:
                                    logger.info(f"Gemini output: {text[:100]}...")
                            except asyncio.TimeoutError:
                                logger.error("Gemini request timed out.")

                except httpx.HTTPError as e:
                    logger.error(f"HTTP Error querying Wikimedia: {e}")
                except Exception as e:
                    logger.error(f"Unexpected error in daemon loop: {e}")

                # Small sleep before next iteration
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=60.0)
                except asyncio.TimeoutError:
                    pass

        finally:
            if self.client and not self.client.is_closed:
                await self.client.aclose()
            logger.info("Daemon loop stopped.")
            await self._safe_send_message("Daemon loop stopped.")

    def start(self):
        if self._task is None:
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_loop())
            logger.info("Daemon started.")

    async def stop(self):
        if self._task is not None:
            self._stop_event.set()
            await self._task
            self._task = None
            logger.info("Daemon stopped.")
