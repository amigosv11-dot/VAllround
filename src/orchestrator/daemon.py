import asyncio
import logging
import httpx
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, callback_photo, callback_message):
        self.callback_photo = callback_photo
        self.callback_message = callback_message
        self._stop_event = asyncio.Event()
        self._task = None
        self.client = None
        self.seen_urls = set()

    def start(self):
        if self._task is None:
            if getattr(self, 'client', None) and self.client.is_closed:
                self.client = None
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_loop())
            logger.info("[ParserDaemon] Started.")

    def stop(self):
        if self._task is not None:
            self._stop_event.set()
            # Do not cancel task to allow graceful exit
            self._task = None
            logger.info("[ParserDaemon] Stopped.")

    async def _run_loop(self):
        url = "https://commons.wikimedia.org/w/api.php"
        continue_params = {}

        while not self._stop_event.is_set():
            try:
                if getattr(self, 'client', None) is None or self.client.is_closed:
                    self.client = httpx.AsyncClient(timeout=30.0)

                params = {
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrsearch": "Bangladesh",
                    "gsrnamespace": "6",
                    "gsrlimit": "2",
                    "prop": "imageinfo",
                    "iiprop": "url",
                }
                params.update(continue_params)

                headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}
                resp = await self.client.get(url, params=params, headers=headers)

                if resp.status_code != 200:
                    logger.error(f"[ParserDaemon] HTTP {resp.status_code}")
                    await asyncio.sleep(60)
                    continue

                data = resp.json()
                if not data:
                    logger.error("[ParserDaemon] Empty response")
                    await asyncio.sleep(60)
                    continue

                continue_params = data.get("continue", {})
                pages = data.get("query", {}).get("pages", {})

                if not pages:
                    logger.info("[ParserDaemon] Pagination ended. Resetting.")
                    continue_params = {}
                    await asyncio.sleep(60)
                    continue

                for page_id, page_data in pages.items():
                    if self._stop_event.is_set():
                        break

                    imageinfo = page_data.get("imageinfo", [])
                    if not imageinfo:
                        continue

                    image_url = imageinfo[0].get("url")
                    if not image_url or image_url in self.seen_urls:
                        continue

                    self.seen_urls.add(image_url)

                    # Download image
                    img_resp = await self.client.get(image_url, timeout=30.0)
                    if img_resp.status_code != 200:
                        continue

                    img_bytes = img_resp.content

                    # Infer MIME type from URL extension
                    ext = image_url.split(".")[-1].lower()
                    mime_type = "image/jpeg"
                    if ext == "png": mime_type = "image/png"
                    elif ext == "webp": mime_type = "image/webp"

                    import base64
                    b64_data = base64.b64encode(img_bytes).decode("utf-8")

                    # Process with Gemini
                    gemini_prompt = "You have permission to run scripts to parse and surf. Analyze this image from Bangladesh. Provide a detailed description of the environment, camera angle, and elements useful for setting up a highly realistic scene."
                    gemini_payload = [
                        gemini_prompt,
                        {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                    ]

                    try:
                        gemini_res = await asyncio.wait_for(
                            ask_gemini(gemini_payload, model="gemini-2.0-flash"),
                            timeout=60.0
                        )
                    except TimeoutError:
                        logger.error("[ParserDaemon] Gemini timeout")
                        continue

                    if gemini_res.get("status") == "error":
                        err_msg = str(gemini_res.get("error", "")).lower()
                        if "quota" in err_msg or "429" in err_msg:
                            logger.error("[ParserDaemon] Gemini quota exhausted. Sleeping 5 hours.")
                            await asyncio.sleep(5 * 3600)
                        continue

                    raw_description = gemini_res.get("text", "")
                    if not raw_description:
                        continue

                    # Process with Claude
                    claude_prompt = f"You have permission to run scripts to parse and surf. Based on the following raw description of an image from Bangladesh, create a finalized structured report for setting up a highly realistic scene:\n\n{raw_description}"
                    try:
                        claude_res = await asyncio.wait_for(
                            ask_claude(claude_prompt, model="claude-opus"),
                            timeout=60.0
                        )
                    except TimeoutError:
                        logger.error("[ParserDaemon] Claude timeout")
                        continue

                    if claude_res.get("status") == "error":
                        err_msg = str(claude_res.get("error", "")).lower()
                        if "quota" in err_msg or "429" in err_msg:
                            logger.error("[ParserDaemon] Claude quota exhausted. Sleeping 5 hours.")
                            await asyncio.sleep(5 * 3600)
                        continue

                    final_report = claude_res.get("text", "")
                    if not final_report:
                        continue

                    # Send output
                    try:
                        await self.callback_photo(photo=img_bytes)
                        try:
                            await self.callback_message(text=final_report, parse_mode="Markdown")
                        except Exception as e:
                            logger.error(f"[ParserDaemon] Markdown failed, falling back to plain text: {e}")
                            await self.callback_message(text=final_report)
                    except Exception as e:
                        logger.error(f"[ParserDaemon] Failed to send to Telegram: {e}")

                    # Explicit sleep inside the loop, after processing an item
                    await asyncio.sleep(10)

                # Explicit sleep at end of page
                await asyncio.sleep(5)

            except Exception as e:
                logger.error(f"[ParserDaemon] Loop error: {e}")
                await asyncio.sleep(60)

        if getattr(self, 'client', None):
            await self.client.aclose()
            self.client = None
