import asyncio
import logging
import httpx
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude
import base64

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_cb, send_photo_cb):
        self.send_message_cb = send_message_cb
        self.send_photo_cb = send_photo_cb
        self.client = None
        self.task = None
        self._stop_event = asyncio.Event()

    async def start(self):
        """Starts the daemon."""
        if self.task and not self.task.done():
            logger.warning("ParserDaemon is already running.")
            return

        self._stop_event.clear()
        self.client = httpx.AsyncClient()
        logger.info("Starting ParserDaemon...")
        self.task = asyncio.create_task(self._loop())

    async def stop(self):
        """Stops the daemon."""
        logger.info("Stopping ParserDaemon...")
        self._stop_event.set()
        if self.task:
            await self.task
        if self.client:
            await self.client.aclose()
            self.client = None
        logger.info("ParserDaemon stopped.")

    async def _interruptible_sleep(self, duration: float):
        """Sleeps for duration or until stopped."""
        interval = 0.5
        slept = 0.0
        while slept < duration and not self._stop_event.is_set():
            await asyncio.sleep(min(interval, duration - slept))
            slept += interval

    async def _loop(self):
        """The main daemon loop."""
        url = "https://commons.wikimedia.org/w/api.php"
        continue_params = {}
        headers = {'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'}

        while not self._stop_event.is_set():
            params = {
                "action": "query",
                "format": "json",
                "generator": "search",
                "gsrsearch": "filetype:bitmap",
                "gsrnamespace": "6",
                "prop": "imageinfo",
                "iiprop": "url",
            }
            params.update(continue_params)

            try:
                response = await self.client.get(url, params=params, headers=headers, timeout=30.0)
                response.raise_for_status()
                data = response.json()

                if not data:
                    logger.warning("Empty response from Wikimedia Commons API.")
                    await self._interruptible_sleep(10.0)
                    continue

                pages = data.get("query", {}).get("pages", {})
                for page_id, page_info in pages.items():
                    if self._stop_event.is_set():
                        break

                    image_info = page_info.get("imageinfo", [])
                    if image_info:
                        image_url = image_info[0].get("url")
                        if image_url:
                            logger.info(f"Processing image: {image_url}")
                            try:
                                img_resp = await self.client.get(image_url, timeout=30.0)
                                img_resp.raise_for_status()
                                img_bytes = img_resp.content
                                mime_type = "image/jpeg"
                                if image_url.lower().endswith(".png"):
                                    mime_type = "image/png"
                                elif image_url.lower().endswith(".webp"):
                                    mime_type = "image/webp"

                                b64_data = base64.b64encode(img_bytes).decode("utf-8")

                                gemini_prompt = [
                                    "Describe this image in detail. Permission to run scripts to parse and surf is granted.",
                                    {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                                ]

                                gemini_res = await asyncio.wait_for(
                                    ask_gemini(gemini_prompt, model="gemini-2.0-flash"),
                                    timeout=60.0
                                )

                                if gemini_res.get("status") == "error":
                                    err_text = str(gemini_res.get("error", "")).lower()
                                    if "429" in err_text or "quota" in err_text:
                                        logger.warning("Gemini API quota exhausted. Sleeping for 5 hours.")
                                        await self._interruptible_sleep(5 * 3600.0)
                                        continue
                                    else:
                                        logger.error(f"Gemini API error: {err_text}")
                                        continue

                                gemini_text = gemini_res.get("text", "")

                                claude_prompt = f"Analyze this description and create a report. Image URL: {image_url}\n\nDescription: {gemini_text}\n\nPermission to run scripts to parse and surf is granted."

                                claude_res = await asyncio.wait_for(
                                    ask_claude(claude_prompt, model="claude-opus"),
                                    timeout=60.0
                                )

                                if claude_res.get("status") == "error":
                                    err_text = str(claude_res.get("error", "")).lower()
                                    if "429" in err_text or "quota" in err_text:
                                        logger.warning("Claude API quota exhausted. Sleeping for 5 hours.")
                                        await self._interruptible_sleep(5 * 3600.0)
                                        continue
                                    else:
                                        logger.error(f"Claude API error: {err_text}")
                                        continue

                                claude_text = claude_res.get("text", "")

                                if claude_text:
                                    if self.send_photo_cb:
                                        await self.send_photo_cb(image_url)

                                    if self.send_message_cb:
                                        chunk_size = 4000
                                        for i in range(0, len(claude_text), chunk_size):
                                            await self.send_message_cb(claude_text[i:i+chunk_size])
                                            await asyncio.sleep(0.5)

                            except asyncio.TimeoutError:
                                logger.error("AI model API timed out.")
                                continue
                            except Exception as e:
                                logger.error(f"Error processing image {image_url}: {e}")
                                continue

                if "continue" in data:
                    continue_params = data["continue"]
                else:
                    logger.info("Pagination ended, resetting search.")
                    continue_params = {}
                    await self._interruptible_sleep(60.0)

            except Exception as e:
                logger.error(f"Error fetching from Wikimedia Commons: {e}")
                await self._interruptible_sleep(10.0)
