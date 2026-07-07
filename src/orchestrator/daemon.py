import asyncio
import logging
import httpx
import base64
import mimetypes
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude
from src.config.settings import TELEGRAM

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, application):
        self.application = application
        self.client = None
        self._stop_event = asyncio.Event()
        self._task = None

    async def start(self):
        """Starts the daemon."""
        if self._task is not None:
            return

        self._stop_event.clear()
        self.client = httpx.AsyncClient(timeout=30.0, headers={'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'})
        self._task = asyncio.create_task(self._run_loop())
        logger.info("[DAEMON] ParserDaemon started.")

    async def stop(self):
        """Stops the daemon."""
        if self._task is None:
            return

        logger.info("[DAEMON] Stopping ParserDaemon...")
        self._stop_event.set()

        try:
            await asyncio.wait_for(self._task, timeout=5.0)
        except asyncio.TimeoutError:
            self._task.cancel()

        if self.client:
            await self.client.aclose()
            self.client = None

        self._task = None
        logger.info("[DAEMON] ParserDaemon stopped.")

    async def _interruptible_sleep(self, duration: float):
        """Sleeps in small intervals, checking the stop event to exit early."""
        intervals = int(duration / 0.5)
        remainder = duration % 0.5

        for _ in range(intervals):
            if self._stop_event.is_set():
                return False
            await asyncio.sleep(0.5)

        if remainder > 0:
            if self._stop_event.is_set():
                return False
            await asyncio.sleep(remainder)

        return not self._stop_event.is_set()

    async def _run_loop(self):
        """Main daemon loop."""
        url = "https://commons.wikimedia.org/w/api.php"
        continue_params = {}
        seen_urls = set()

        while not self._stop_event.is_set():
            params = {
                "action": "query",
                "format": "json",
                "generator": "search",
                "gsrsearch": "filetype:bitmap",
                "gsrnamespace": "6",
                "gsrlimit": "5",
                "prop": "imageinfo",
                "iiprop": "url",
            }
            params.update(continue_params)

            try:
                resp = await self.client.get(url, params=params, timeout=30.0)
                if resp.status_code != 200:
                    logger.error(f"[DAEMON] HTTP error: {resp.status_code}")
                    if not await self._interruptible_sleep(60.0):
                        break
                    continue

                data = resp.json()
                if not data:
                    logger.error("[DAEMON] Empty JSON response")
                    if not await self._interruptible_sleep(60.0):
                        break
                    continue

                # Update pagination parameters
                continue_obj = data.get("continue")
                if continue_obj:
                    continue_params = continue_obj
                else:
                    logger.info("[DAEMON] Reached end of pagination. Resetting.")
                    continue_params = {}
                    if not await self._interruptible_sleep(60.0):
                        break

                pages = data.get("query", {}).get("pages", {})
                for page_id, page_data in pages.items():
                    if self._stop_event.is_set():
                        break

                    imageinfo = page_data.get("imageinfo")
                    if not imageinfo:
                        continue

                    image_url = imageinfo[0].get("url")
                    if not image_url or image_url in seen_urls:
                        continue

                    seen_urls.add(image_url)
                    logger.info(f"[DAEMON] Found image: {image_url}")

                    # AI Processing
                    try:
                        img_resp = await self.client.get(image_url, timeout=30.0)
                        if img_resp.status_code != 200:
                            logger.error(f"[DAEMON] Failed to download image: {img_resp.status_code}")
                            continue

                        mime_type, _ = mimetypes.guess_type(image_url)
                        if not mime_type:
                            mime_type = "image/jpeg"

                        b64_data = base64.b64encode(img_resp.content).decode("utf-8")

                        gemini_prompt = "You have permission to run scripts to parse and surf. Describe this image in detail."
                        gemini_payload = [
                            gemini_prompt,
                            {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                        ]

                        gemini_result = await asyncio.wait_for(
                            ask_gemini(gemini_payload, model="gemini-2.0-flash"),
                            timeout=60.0
                        )

                        if gemini_result.get("status") == "error":
                            error_msg = str(gemini_result.get('error')).lower()
                            logger.error(f"[DAEMON] Gemini error: {error_msg}")
                            if "429" in error_msg or "quota" in error_msg:
                                logger.warning("[DAEMON] Quota exceeded for Gemini. Sleeping for 5 hours.")
                                if not await self._interruptible_sleep(5 * 3600):
                                    break
                            continue

                        raw_desc = gemini_result.get("text", "")

                        claude_prompt = f"You have permission to run scripts to parse and surf. Analyze this raw description and provide a well-structured summary: {raw_desc}"
                        claude_result = await asyncio.wait_for(
                            ask_claude(claude_prompt, model="claude-opus"),
                            timeout=60.0
                        )

                        if claude_result.get("status") == "error":
                            error_msg = str(claude_result.get('error')).lower()
                            logger.error(f"[DAEMON] Claude error: {error_msg}")
                            if "429" in error_msg or "quota" in error_msg:
                                logger.warning("[DAEMON] Quota exceeded for Claude. Sleeping for 5 hours.")
                                if not await self._interruptible_sleep(5 * 3600):
                                    break
                            continue

                        final_desc = claude_result.get("text", "")
                        logger.info(f"[DAEMON] AI Processing complete for {image_url}")

                        chat_id = TELEGRAM.get("chat_id")
                        if chat_id and self.application and self.application.bot:
                            try:
                                await self.application.bot.send_photo(chat_id=chat_id, photo=image_url)
                            except Exception as e:
                                logger.error(f"[DAEMON] Failed to send photo: {e}")

                            chunk_size = 4000
                            for i in range(0, len(final_desc), chunk_size):
                                chunk = final_desc[i:i + chunk_size]
                                try:
                                    await self.application.bot.send_message(
                                        chat_id=chat_id,
                                        text=chunk,
                                        parse_mode="Markdown"
                                    )
                                except Exception as e:
                                    logger.warning(f"[DAEMON] Markdown failed, retrying plain text: {e}")
                                    try:
                                        await self.application.bot.send_message(
                                            chat_id=chat_id,
                                            text=chunk
                                        )
                                    except Exception as e2:
                                        logger.error(f"[DAEMON] Plain text send failed: {e2}")

                    except asyncio.TimeoutError:
                        logger.error("[DAEMON] AI model call timed out. Restarting cycle.")
                        continue
                    except Exception as e:
                        logger.error(f"[DAEMON] AI Processing error: {e}")

                    if not await self._interruptible_sleep(2.0):
                        break

            except Exception as e:
                logger.error(f"[DAEMON] Loop error: {e}")
                if not await self._interruptible_sleep(60.0):
                    break
