import asyncio
import logging
import httpx
import base64
from typing import Callable, Optional

from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback: Callable[[str], None]):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task: Optional[asyncio.Task] = None
        self.client: Optional[httpx.AsyncClient] = None
        self.seen_urls = set()

    async def _safe_send(self, msg: str):
        try:
            if asyncio.iscoroutinefunction(self.send_message_callback):
                await self.send_message_callback(msg)
            else:
                self.send_message_callback(msg)
        except Exception as e:
            logger.error(f"Error in send_message_callback: {e}")

    async def start(self):
        if self._task is not None:
            return

        self._stop_event.clear()
        if getattr(self, 'client', None) is None or self.client.is_closed:
            self.client = httpx.AsyncClient(
                timeout=30.0,
                headers={"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}
            )

        self._task = asyncio.create_task(self._run_loop())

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

    async def _handle_quota(self):
        logger.warning("Quota exhausted. Sleeping for 5 hours.")
        slept = 0
        while slept < 5 * 3600 and not self._stop_event.is_set():
            await asyncio.sleep(60)
            slept += 60

    async def _run_loop(self):
        try:
            continue_params = {}
            while not self._stop_event.is_set():
                await asyncio.sleep(2) # Prevent tight looping

                params = {
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": "nature",
                    "gsrnamespace": "6",
                    "prop": "imageinfo",
                    "iiprop": "url",
                    "format": "json"
                }
                params.update(continue_params)

                try:
                    response = await self.client.get("https://commons.wikimedia.org/w/api.php", params=params)
                    if response.status_code == 429:
                        await self._handle_quota()
                        continue

                    data = response.json()
                except Exception as e:
                    logger.error(f"Error fetching from Wikimedia: {e}")
                    await asyncio.sleep(5)
                    continue

                if not data:
                    logger.error("Empty data from Wikimedia.")
                    await asyncio.sleep(5)
                    continue

                continue_params = data.get("continue", {})

                pages = data.get("query", {}).get("pages", {})
                if not pages:
                    continue

                for page_id, page_info in pages.items():
                    if self._stop_event.is_set():
                        break

                    image_info = page_info.get("imageinfo", [])
                    if not image_info:
                        await asyncio.sleep(0.1)
                        continue

                    image_url = image_info[0].get("url", "")
                    if not image_url or image_url in self.seen_urls:
                        await asyncio.sleep(0.1)
                        continue

                    ext = image_url.lower().split('.')[-1]
                    if ext not in ['jpg', 'jpeg', 'png', 'webp']:
                        await asyncio.sleep(0.1)
                        continue

                    self.seen_urls.add(image_url)

                    try:
                        img_resp = await self.client.get(image_url)
                        if img_resp.status_code == 429:
                            await self._handle_quota()
                            break
                        img_bytes = img_resp.content
                        b64_data = base64.b64encode(img_bytes).decode("utf-8")
                        mime_type = f"image/{ext}" if ext != 'jpg' else "image/jpeg"
                    except Exception as e:
                        logger.error(f"Failed to download image {image_url}: {e}")
                        await asyncio.sleep(1)
                        continue

                    prompt = "Analyze this image and describe it. You have permission to run scripts to parse and surf."

                    # Claude (text prompt with URL)
                    claude_prompt = f"{prompt} Image URL: {image_url}"
                    try:
                        claude_res = await asyncio.wait_for(
                            ask_claude(question=claude_prompt, model="claude-opus"),
                            timeout=60.0
                        )
                        err_str = str(claude_res.get("error", "")).lower()
                        if "429" in err_str or "quota" in err_str:
                            await self._handle_quota()
                            break

                        if claude_res.get("status") == "ok" and claude_res.get("text"):
                            await self._safe_send(f"Claude: {claude_res['text'][:1000]}")
                    except asyncio.TimeoutError:
                        logger.warning("Claude request timed out.")
                    except Exception as e:
                        logger.error(f"Claude request error: {e}")

                    # Gemini (inline base64 data)
                    gemini_prompt = [
                        prompt,
                        {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                    ]
                    try:
                        gemini_res = await asyncio.wait_for(
                            ask_gemini(question=gemini_prompt, model="gemini-2.0-flash"),
                            timeout=60.0
                        )
                        err_str = str(gemini_res.get("error", "")).lower()
                        if "429" in err_str or "quota" in err_str:
                            await self._handle_quota()
                            break

                        if gemini_res.get("status") == "ok" and gemini_res.get("text"):
                            await self._safe_send(f"Gemini: {gemini_res['text'][:1000]}")
                    except asyncio.TimeoutError:
                        logger.warning("Gemini request timed out.")
                    except Exception as e:
                        logger.error(f"Gemini request error: {e}")

                    await asyncio.sleep(1)
        finally:
            await self._safe_send("ParserDaemon has stopped.")
