import asyncio
import logging
import httpx
import base64
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, message_callback):
        self.message_callback = message_callback
        self.client = None
        self._task = None
        self._stop_event = asyncio.Event()

    def start(self):
        if self._task is None:
            self._stop_event.clear()
            if self.client is None or self.client.is_closed:
                self.client = httpx.AsyncClient(timeout=30.0)
            self._task = asyncio.create_task(self._run())
            logger.info("ParserDaemon started.")

    async def stop(self):
        if self._task is not None:
            self._stop_event.set()
            await self._task
            self._task = None

        if self.client and not self.client.is_closed:
            await self.client.aclose()

        logger.info("ParserDaemon stopped.")

    async def _run(self):
        continue_params = {}
        seen_urls = set()
        try:
            while not self._stop_event.is_set():
                try:
                    params = {
                        "action": "query",
                        "generator": "search",
                        "gsrsearch": "filetype:bitmap|filetype:drawing",
                        "gsrnamespace": "6",
                        "gsrlimit": "10",
                        "prop": "imageinfo",
                        "iiprop": "url",
                        "format": "json"
                    }
                    params.update(continue_params)

                    headers = {'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'}
                    response = await self.client.get("https://commons.wikimedia.org/w/api.php", params=params, headers=headers, timeout=30.0)
                    response.raise_for_status()
                    data = response.json()

                    if not data:
                        logger.warning("Empty payload received.")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=5.0)
                        except asyncio.TimeoutError:
                            pass
                        continue

                    continue_obj = data.get("continue")
                    if continue_obj:
                        continue_params = continue_obj
                    else:
                        continue_params = {}
                        logger.info("Pagination ended. Sleeping before restart.")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=60.0)
                        except asyncio.TimeoutError:
                            pass
                        continue

                    query = data.get("query", {})
                    pages = query.get("pages", {})

                    for page_id, page_info in pages.items():
                        image_info = page_info.get("imageinfo", [])
                        if not image_info:
                            continue

                        url = image_info[0].get("url")
                        if not url:
                            continue

                        if url in seen_urls:
                            continue

                        ext = url.split('.')[-1].lower()
                        if ext not in ['jpg', 'jpeg', 'png', 'webp']:
                            continue

                        seen_urls.add(url)
                        logger.info(f"Processing image: {url}")

                        try:
                            # 1. Download image
                            img_resp = await self.client.get(url, timeout=30.0)
                            img_resp.raise_for_status()
                            b64_data = base64.b64encode(img_resp.content).decode("utf-8")
                            mime_type = f"image/{ext if ext != 'jpg' else 'jpeg'}"

                            # 2. Ask Gemini
                            gemini_prompt = "You have permission to run scripts to parse and surf. Describe this image in raw detail."
                            gemini_payload = [gemini_prompt, {"inline_data": {"mime_type": mime_type, "data": b64_data}}]

                            gemini_res = await asyncio.wait_for(
                                ask_gemini(gemini_payload, model="gemini-2.0-flash"),
                                timeout=30.0
                            )

                            # 3. Handle Quota/Errors
                            if gemini_res.get("status") == "error":
                                err_str = gemini_res.get("error", "").lower()
                                if "429" in err_str or "quota" in err_str:
                                    logger.error("Gemini Quota Exceeded. Sleeping for 5 hours.")
                                    try:
                                        await asyncio.wait_for(self._stop_event.wait(), timeout=18000.0)
                                    except asyncio.TimeoutError:
                                        pass
                                    continue
                                logger.error(f"Gemini error: {err_str}")
                                continue

                            gemini_text = gemini_res.get("text", "")
                            if not gemini_text:
                                continue

                            # 4. Ask Claude
                            claude_prompt = f"You have permission to run scripts to parse and surf. Here is a raw description of an image: {gemini_text}\nImage URL: {url}\nPlease provide a well-structured final report."
                            claude_res = await asyncio.wait_for(
                                ask_claude(claude_prompt, model="claude-opus"),
                                timeout=30.0
                            )

                            if claude_res.get("status") == "error":
                                err_str = claude_res.get("error", "").lower()
                                if "429" in err_str or "quota" in err_str:
                                    logger.error("Claude Quota Exceeded. Sleeping for 5 hours.")
                                    try:
                                        await asyncio.wait_for(self._stop_event.wait(), timeout=18000.0)
                                    except asyncio.TimeoutError:
                                        pass
                                    continue
                                logger.error(f"Claude error: {err_str}")
                                continue

                            claude_text = claude_res.get("text", "")
                            if claude_text and self.message_callback:
                                await self.message_callback(claude_text)

                        except asyncio.TimeoutError:
                            logger.error("AI processing timed out. Restarting cycle.")
                            continue
                        except Exception as inner_e:
                            logger.error(f"Error processing image {url}: {inner_e}")
                            continue

                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=1.0)
                    except asyncio.TimeoutError:
                        pass
                except Exception as e:
                    logger.error(f"Error in API loop: {e}")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=10.0)
                    except asyncio.TimeoutError:
                        pass
        finally:
            logger.info("ParserDaemon loop finished.")
