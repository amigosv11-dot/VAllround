import asyncio
import logging
import httpx
from typing import Callable, Optional
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

# Constants for Wikimedia API
WIKI_API_URL = "https://commons.wikimedia.org/w/api.php"
USER_AGENT = "VAllroundBot/1.0 (contact@vallround.com)"

PROMPT = "Опиши это изображение детально. У тебя есть permission to run scripts to parse and surf."

class ParserDaemon:
    def __init__(self, send_message_callback: Callable):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task: Optional[asyncio.Task] = None
        self.seen_urls = set()
        self.client: Optional[httpx.AsyncClient] = None

    async def _sleep_interruptible(self, delay: float) -> bool:
        """
        Sleeps for `delay` seconds, but can be interrupted by `_stop_event`.
        Returns True if interrupted (stop event set), False if sleep completed naturally.
        """
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=delay)
            return True
        except asyncio.TimeoutError:
            return False

    def start(self):
        """Starts the background daemon if not already running."""
        if self._task is None:
            self._stop_event.clear()
            if getattr(self, 'client', None) and self.client.is_closed:
                self.client = None
            self._task = asyncio.create_task(self._run_loop())

    async def stop(self):
        """Signals the daemon to stop and waits for it to finish."""
        if self._task is not None:
            self._stop_event.set()
            await self._task
            self._task = None

    async def _safe_send_message(self, text: str):
        try:
            await self.send_message_callback(text)
        except Exception as e:
            logger.error(f"Failed to send message: {e}")

    async def _run_loop(self):
        """Main daemon loop to parse and process images."""
        if self.client is None or self.client.is_closed:
            self.client = httpx.AsyncClient(timeout=30.0, headers={"User-Agent": USER_AGENT})

        continue_param = {}

        try:
            while not self._stop_event.is_set():
                try:
                    params = {
                        "action": "query",
                        "generator": "search",
                        "gsrsearch": "filetype:bitmap",
                        "gsrnamespace": "6",
                        "prop": "imageinfo",
                        "iiprop": "url",
                        "format": "json",
                        "gsrlimit": "10",
                    }
                    params.update(continue_param)

                    response = await self.client.get(WIKI_API_URL, params=params)
                    if response.status_code == 429:
                        logger.warning("Wikimedia API returned 429. Sleeping for 5 hours.")
                        if await self._sleep_interruptible(5 * 3600):
                            break
                        continue

                    response.raise_for_status()
                    data = response.json()

                    if not data:
                        logger.error("Wikimedia API returned empty data.")
                        if await self._sleep_interruptible(60):
                            break
                        continue

                    if "continue" in data:
                        continue_param = data["continue"]
                    else:
                        continue_param = {} # Restart from beginning if no continue

                    pages = data.get("query", {}).get("pages", {})

                    if not pages:
                        if await self._sleep_interruptible(60):
                            break
                        continue

                    for page_id, page_data in pages.items():
                        if self._stop_event.is_set():
                            break

                        imageinfo = page_data.get("imageinfo", [])
                        if not imageinfo:
                            continue

                        url = imageinfo[0].get("url")
                        if not url:
                            continue

                        # Check extension
                        ext = url.split('.')[-1].lower()
                        if ext not in ['jpg', 'jpeg', 'png', 'webp']:
                            continue

                        if url in self.seen_urls:
                            continue

                        self.seen_urls.add(url)

                        # Fetch image
                        img_resp = await self.client.get(url)
                        if img_resp.status_code != 200:
                            continue

                        image_bytes = img_resp.content

                        # Call Models (alternating or just testing both)
                        # We will try Gemini first, if it fails, try Claude

                        import base64
                        b64_data = base64.b64encode(image_bytes).decode("utf-8")
                        gemini_question = [
                            {"text": PROMPT},
                            {"inline_data": {"mime_type": f"image/{ext if ext != 'jpg' else 'jpeg'}", "data": b64_data}}
                        ]

                        # Use wait_for to recover from hung models
                        try:
                            gemini_res = await asyncio.wait_for(ask_gemini(gemini_question, model="gemini-2.0-flash"), timeout=60.0)
                        except asyncio.TimeoutError:
                            logger.error("Gemini timed out")
                            gemini_res = {"status": "error", "error": "TimeoutError"}

                        # Also check quota / 429 in result
                        if gemini_res.get("status") == "error":
                            err_str = str(gemini_res.get("error", "")).lower()
                            if "429" in err_str or "quota" in err_str:
                                logger.warning("Gemini Quota Exceeded. Sleeping for 5 hours.")
                                if await self._sleep_interruptible(5 * 3600):
                                    break
                                continue
                        else:
                            text = gemini_res.get("text", "")
                            if text:
                                await self._safe_send_message(f"Gemini (url: {url}):\n{text[:500]}")

                        # Claude
                        claude_prompt = f"{PROMPT}\nImage URL: {url}"
                        try:
                            claude_res = await asyncio.wait_for(ask_claude(claude_prompt, model="claude-opus"), timeout=60.0)
                        except asyncio.TimeoutError:
                            logger.error("Claude timed out")
                            claude_res = {"status": "error", "error": "TimeoutError"}

                        if claude_res.get("status") == "error":
                            err_str = str(claude_res.get("error", "")).lower()
                            if "429" in err_str or "quota" in err_str:
                                logger.warning("Claude Quota Exceeded. Sleeping for 5 hours.")
                                if await self._sleep_interruptible(5 * 3600):
                                    break
                                continue
                        else:
                            text = claude_res.get("text", "")
                            if text:
                                await self._safe_send_message(f"Claude (url: {url}):\n{text[:500]}")

                    # Sleep between batches
                    if await self._sleep_interruptible(10):
                        break

                except Exception as e:
                    logger.error(f"Daemon error in loop: {e}")
                    if await self._sleep_interruptible(60):
                        break

        finally:
            if self.client and not self.client.is_closed:
                await self.client.aclose()
            logger.info("Daemon loop stopped.")
            await self._safe_send_message("Daemon остановлен.")
