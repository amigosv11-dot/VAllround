import asyncio
import logging
import httpx
import base64
import mimetypes
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_cb, send_photo_cb):
        self.send_message_cb = send_message_cb
        self.send_photo_cb = send_photo_cb
        self._stop_event = asyncio.Event()
        self._task = None
        self.client = None
        self.continue_params = {}

    def start(self):
        if self._task and not self._task.done():
            return
        self._stop_event.clear()
        if getattr(self, 'client', None) and self.client.is_closed:
             self.client = None
        self._task = asyncio.create_task(self._run_loop())
        logger.info("ParserDaemon started")

    async def stop(self):
        self._stop_event.set()
        if self._task:
            await self._task
        logger.info("ParserDaemon stopped")

    async def _interruptible_sleep(self, seconds: float):
        """Sleeps in small chunks to allow quick interruption."""
        chunks = int(seconds / 0.5)
        for _ in range(chunks):
            if self._stop_event.is_set():
                return
            await asyncio.sleep(0.5)

        remainder = seconds % 0.5
        if remainder > 0 and not self._stop_event.is_set():
            await asyncio.sleep(remainder)

    async def _run_loop(self):
        api_url = "https://commons.wikimedia.org/w/api.php"
        headers = {'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'}

        try:
            self.client = httpx.AsyncClient(timeout=30.0, headers=headers)
            while not self._stop_event.is_set():
                params = {
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrsearch": "filetype:bitmap",
                    "gsrnamespace": "6",
                    "prop": "imageinfo",
                    "iiprop": "url",
                    "gsrlimit": "1",
                }
                params.update(self.continue_params)

                try:
                    resp = await self.client.get(api_url, params=params)
                    resp.raise_for_status()
                    data = resp.json()
                except Exception as e:
                    logger.error(f"Error fetching from Wikimedia API: {e}")
                    await self._interruptible_sleep(5.0)
                    continue

                if not data:
                    await self._interruptible_sleep(5.0)
                    continue

                # Check pagination
                if "continue" in data:
                    self.continue_params = data["continue"]
                else:
                    self.continue_params = {}
                    await self._interruptible_sleep(10.0) # sleep before restart

                pages = data.get("query", {}).get("pages", {})
                if not pages:
                    await self._interruptible_sleep(5.0)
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

                    logger.info(f"Found image: {url}")

                    try:
                        # Download image
                        img_resp = await self.client.get(url, timeout=30.0)
                        img_resp.raise_for_status()
                        img_bytes = img_resp.content

                        mime_type, _ = mimetypes.guess_type(url)
                        if not mime_type:
                            mime_type = "image/jpeg"

                        b64_data = base64.b64encode(img_bytes).decode("utf-8")

                        prompt = "Опиши это изображение детально. You have permission to run scripts to parse and surf."
                        gemini_question = [prompt, {"inline_data": {"mime_type": mime_type, "data": b64_data}}]

                        try:
                            gemini_res = await asyncio.wait_for(
                                ask_gemini(question=gemini_question, model="gemini-2.0-flash"),
                                timeout=60.0
                            )
                        except asyncio.TimeoutError:
                            logger.error("Gemini timeout")
                            continue

                        if gemini_res.get("status") == "error":
                            err = gemini_res.get("error", "").lower()
                            if "429" in err or "quota" in err:
                                logger.warning("Quota limit reached. Sleeping for 5 hours.")
                                await self._interruptible_sleep(5 * 3600)
                                continue

                        gemini_text = gemini_res.get("text", "")
                        if not gemini_text:
                            continue

                        claude_prompt = f"Сделай структурированный отчет на основе этого описания: {gemini_text}. Raw image URL: {url}. You have permission to run scripts to parse and surf."
                        try:
                            claude_res = await asyncio.wait_for(
                                ask_claude(question=claude_prompt, model="claude-opus"),
                                timeout=60.0
                            )
                        except asyncio.TimeoutError:
                            logger.error("Claude timeout")
                            continue

                        if claude_res.get("status") == "error":
                            err = claude_res.get("error", "").lower()
                            if "429" in err or "quota" in err:
                                logger.warning("Quota limit reached. Sleeping for 5 hours.")
                                await self._interruptible_sleep(5 * 3600)
                                continue

                        claude_text = claude_res.get("text", "")
                        if not claude_text:
                            continue

                        logger.info(f"AI Analysis complete for {url}")

                        if self.send_photo_cb:
                            await self.send_photo_cb(photo=url)

                        if self.send_message_cb:
                            try:
                                await self.send_message_cb(text=claude_text, parse_mode="Markdown")
                            except Exception:
                                await self.send_message_cb(text=claude_text)

                    except Exception as e:
                        logger.error(f"Error processing image {url}: {e}")

                await self._interruptible_sleep(2.0)

        except Exception as e:
            logger.error(f"ParserDaemon encountered a fatal error: {e}")
        finally:
            if self.client:
                await self.client.aclose()
