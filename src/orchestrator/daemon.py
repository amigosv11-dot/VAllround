import asyncio
import logging
import httpx
import base64
from typing import Callable

from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, callback: Callable = None):
        self._stop_event = asyncio.Event()
        self._task = None
        self.callback = callback
        self.seen_urls = set()
        self.client = None

    async def start(self):
        if self._task is None:
            self._stop_event.clear()
            self.client = httpx.AsyncClient(timeout=30.0)
            self._task = asyncio.create_task(self._run_loop())
            logger.info("ParserDaemon started.")

    async def stop(self):
        self._stop_event.set()
        if self._task:
            await self._task
            self._task = None
        if self.client and not self.client.is_closed:
            await self.client.aclose()
        logger.info("ParserDaemon stopped.")

    async def _send_message(self, text):
        if self.callback:
            try:
                await self.callback(text)
            except Exception as e:
                logger.error(f"Error in callback: {e}")

    async def _run_loop(self):
        try:
            offset = 0
            while not self._stop_event.is_set():
                try:
                    params = {
                        "action": "query",
                        "format": "json",
                        "generator": "search",
                        "gsrsearch": "Bangladesh high quality",
                        "gsrnamespace": "6",
                        "prop": "imageinfo",
                        "iiprop": "url",
                        "gsroffset": offset
                    }
                    headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}

                    try:
                        resp = await self.client.get("https://commons.wikimedia.org/w/api.php", params=params, headers=headers)
                        resp.raise_for_status()
                    except httpx.HTTPStatusError as e:
                        if e.response.status_code == 429:
                            logger.warning("Wikimedia API quota exhausted (429). Sleeping for 5 hours.")
                            await self._send_message("Wikimedia API quota exhausted (429). Sleeping for 5 hours.")
                            try:
                                await asyncio.wait_for(self._stop_event.wait(), 5 * 3600)
                            except asyncio.TimeoutError:
                                pass
                            continue
                        raise
                    except Exception as e:
                        logger.error(f"Error fetching from Wikimedia: {e}")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), 60)
                        except asyncio.TimeoutError:
                            pass
                        continue

                    data = resp.json()

                    if not data:
                        logger.warning("Empty payload from Wikimedia API.")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), 60)
                        except asyncio.TimeoutError:
                            pass
                        continue

                    if "error" in data:
                        err_info = data["error"].get("info", "").lower()
                        if "quota" in err_info:
                            logger.warning(f"Wikimedia API quota exhausted (message). Sleeping for 5 hours. Error: {err_info}")
                            await self._send_message(f"Wikimedia API quota exhausted. Sleeping for 5 hours. Error: {err_info}")
                            try:
                                await asyncio.wait_for(self._stop_event.wait(), 5 * 3600)
                            except asyncio.TimeoutError:
                                pass
                            continue

                        logger.error(f"Wikimedia API error: {data['error']}")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), 60)
                        except asyncio.TimeoutError:
                            pass
                        continue

                    query = data.get("query")
                    if not query:
                        logger.info("No query results from Wikimedia API.")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), 60)
                        except asyncio.TimeoutError:
                            pass
                        continue

                    pages = query.get("pages", {})

                    if not pages:
                        logger.info("No pages in Wikimedia response.")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), 60)
                        except asyncio.TimeoutError:
                            pass
                        continue

                    for page_id, page_info in pages.items():
                        if self._stop_event.is_set():
                            break

                        imageinfo = page_info.get("imageinfo", [])
                        if not imageinfo:
                            continue

                        url = imageinfo[0].get("url")
                        if not url:
                            continue

                        if url in self.seen_urls:
                            continue

                        self.seen_urls.add(url)

                        ext = url.lower().split('.')[-1]
                        if ext not in ['jpg', 'jpeg', 'png', 'webp']:
                            continue

                        logger.info(f"Processing image: {url}")

                        try:
                            img_resp = await self.client.get(url)
                            img_resp.raise_for_status()
                            img_bytes = img_resp.content
                        except Exception as e:
                            logger.error(f"Error downloading image {url}: {e}")
                            continue

                        b64_data = base64.b64encode(img_bytes).decode("utf-8")
                        mime_type = f"image/{ext}" if ext != 'jpg' else "image/jpeg"

                        gemini_prompt = "Analyze this image of Bangladesh in extreme detail. Describe the environment, lighting, weather, people, objects, and overall atmosphere to help set up a realistic scene."

                        gemini_input = [
                            {"text": gemini_prompt},
                            {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                        ]

                        try:
                            gemini_res = await asyncio.wait_for(ask_gemini(gemini_input), timeout=60.0)
                        except asyncio.TimeoutError:
                            logger.error("ask_gemini timed out. Restarting loop.")
                            continue
                        except Exception as e:
                            logger.error(f"Error calling ask_gemini: {e}")
                            if "quota" in str(e).lower() or "429" in str(e):
                                logger.warning("Gemini API quota exhausted. Sleeping for 5 hours.")
                                await self._send_message("Gemini API quota exhausted. Sleeping for 5 hours.")
                                try:
                                    await asyncio.wait_for(self._stop_event.wait(), 5 * 3600)
                                except asyncio.TimeoutError:
                                    pass
                            continue

                        gemini_text = gemini_res.get("text", "")
                        if not gemini_text:
                            continue

                        claude_prompt = f"Here is an image URL: {url}\n\nHere is a detailed description of the environment from Gemini:\n{gemini_text}\n\nPlease generate a final, highly detailed scene summary for setting up a realistic stage or environment based on this information. You have permission to run scripts to parse and surf if needed (though not required here)."

                        try:
                            claude_res = await asyncio.wait_for(ask_claude(claude_prompt), timeout=90.0)
                        except asyncio.TimeoutError:
                            logger.error("ask_claude timed out. Restarting loop.")
                            continue
                        except Exception as e:
                            logger.error(f"Error calling ask_claude: {e}")
                            if "quota" in str(e).lower() or "429" in str(e):
                                logger.warning("Claude API quota exhausted. Sleeping for 5 hours.")
                                await self._send_message("Claude API quota exhausted. Sleeping for 5 hours.")
                                try:
                                    await asyncio.wait_for(self._stop_event.wait(), 5 * 3600)
                                except asyncio.TimeoutError:
                                    pass
                            continue

                        claude_text = claude_res.get("text", "")
                        if claude_text:
                            await self._send_message(f"**Scene Analysis (Bangladesh):**\n[Image Link]({url})\n\n{claude_text}")

                    if "continue" in data and "gsroffset" in data["continue"]:
                        offset = data["continue"]["gsroffset"]
                    else:
                        logger.info("No more pages available from Wikimedia API.")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), 3600)
                        except asyncio.TimeoutError:
                            pass

                except Exception as e:
                    logger.error(f"Unexpected error in ParserDaemon loop: {e}")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), 60)
                    except asyncio.TimeoutError:
                        pass
        finally:
            logger.info("ParserDaemon loop exiting.")
