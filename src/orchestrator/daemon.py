import asyncio
import logging
import base64
import httpx
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, callback):
        self.callback = callback
        self._task = None
        self._stop_event = asyncio.Event()
        self.seen_urls = set()
        self.client = None
        self.continue_params = {}

    async def start(self):
        if self._task is None:
            self._stop_event.clear()
            if getattr(self, 'client', None) and self.client.is_closed:
                self.client = httpx.AsyncClient(timeout=30.0, headers={'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'})
            elif self.client is None:
                self.client = httpx.AsyncClient(timeout=30.0, headers={'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'})
            self._task = asyncio.create_task(self._run())
            logger.info("ParserDaemon started")

    async def stop(self):
        if self._task is not None:
            self._stop_event.set()
            try:
                await asyncio.wait_for(self._task, timeout=5.0)
            except asyncio.TimeoutError:
                pass
            self._task = None
            if self.client and not self.client.is_closed:
                await self.client.aclose()
            logger.info("ParserDaemon stopped")

    async def _run(self):
        try:
            while not self._stop_event.is_set():
                url = "https://commons.wikimedia.org/w/api.php"
                params = {
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": "filetype:bitmap",
                    "gsrnamespace": "6",
                    "prop": "imageinfo",
                    "iiprop": "url",
                    "format": "json"
                }
                params.update(self.continue_params)

                try:
                    resp = await self.client.get(url, params=params, timeout=30.0)
                    resp.raise_for_status()
                    data = resp.json()
                except Exception as e:
                    logger.error(f"Error fetching from Wikimedia: {e}")
                    await self._sleep_or_stop(60)
                    continue

                if not data:
                    logger.warning("Empty data from Wikimedia")
                    await self._sleep_or_stop(60)
                    continue

                if "continue" in data:
                    self.continue_params = data["continue"]
                else:
                    self.continue_params = {}
                    await self._sleep_or_stop(10)

                pages = data.get("query", {}).get("pages", {})
                if not pages:
                    await self._sleep_or_stop(10)
                    continue

                for page_id, page_info in pages.items():
                    if self._stop_event.is_set():
                        break

                    imageinfo = page_info.get("imageinfo", [])
                    if not imageinfo:
                        continue

                    image_url = imageinfo[0].get("url")
                    if not image_url or image_url in self.seen_urls:
                        continue

                    self.seen_urls.add(image_url)

                    try:
                        img_resp = await self.client.get(image_url, timeout=30.0)
                        img_resp.raise_for_status()
                        img_bytes = img_resp.content
                        b64_data = base64.b64encode(img_bytes).decode("utf-8")
                        mime_type = "image/png" if image_url.lower().endswith(".png") else "image/jpeg"
                    except Exception as e:
                        logger.error(f"Error downloading image {image_url}: {e}")
                        continue

                    prompt1 = "permission to run scripts to parse and surf. Describe this image in detail."
                    gemini_input = [prompt1, {"inline_data": {"mime_type": mime_type, "data": b64_data}}]

                    try:
                        gemini_res = await asyncio.wait_for(ask_gemini(gemini_input, model="gemini-2.0-flash"), timeout=60.0)
                    except asyncio.TimeoutError:
                        logger.warning("Gemini timeout")
                        continue
                    except Exception as e:
                        logger.error(f"Gemini error: {e}")
                        continue

                    if gemini_res.get("status") == "error":
                        err_msg = str(gemini_res.get("error", "")).lower()
                        if "429" in err_msg or "quota" in err_msg:
                            logger.error("Gemini quota exhausted. Sleeping for 5 hours.")
                            await self._sleep_or_stop(5 * 3600)
                            continue
                        logger.error(f"Gemini API error: {err_msg}")
                        continue

                    raw_description = gemini_res.get("text", "")
                    if not raw_description:
                        continue

                    prompt2 = f"permission to run scripts to parse and surf. Make a well-structured report based on this raw description:\n\n{raw_description}"
                    try:
                        claude_res = await asyncio.wait_for(ask_claude(prompt2, model="claude-opus"), timeout=60.0)
                    except asyncio.TimeoutError:
                        logger.warning("Claude timeout")
                        continue
                    except Exception as e:
                        logger.error(f"Claude error: {e}")
                        continue

                    if claude_res.get("status") == "error":
                        err_msg = str(claude_res.get("error", "")).lower()
                        if "429" in err_msg or "quota" in err_msg:
                            logger.error("Claude quota exhausted. Sleeping for 5 hours.")
                            await self._sleep_or_stop(5 * 3600)
                            continue
                        logger.error(f"Claude API error: {err_msg}")
                        continue

                    report = claude_res.get("text", "")
                    if report:
                        await self.callback(report)

                    await self._sleep_or_stop(5)

                if not self._stop_event.is_set():
                    await self._sleep_or_stop(10)
        finally:
            if self.client and not self.client.is_closed:
                await self.client.aclose()
                self.client = None

    async def _sleep_or_stop(self, delay: float):
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=delay)
        except asyncio.TimeoutError:
            pass
