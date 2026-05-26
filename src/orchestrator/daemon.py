import asyncio
import base64
import logging
import httpx

from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback=None):
        self._stop_event = asyncio.Event()
        self._task = None
        self.send_message_callback = send_message_callback
        self.seen_urls = set()
        self.client = None

    async def start(self):
        if self._task is None:
            self._stop_event.clear()
            if getattr(self, 'client', None) and self.client.is_closed:
                self.client = httpx.AsyncClient(timeout=30.0)
            elif not getattr(self, 'client', None):
                self.client = httpx.AsyncClient(timeout=30.0)
            self._task = asyncio.create_task(self._run_loop())
            logger.info("[DAEMON] ParserDaemon started.")

    async def stop(self):
        self._stop_event.set()
        if self._task:
            try:
                await asyncio.wait_for(self._task, timeout=5.0)
            except asyncio.TimeoutError:
                pass
            self._task = None
            logger.info("[DAEMON] ParserDaemon stopped.")
        if getattr(self, 'client', None) and not self.client.is_closed:
            await self.client.aclose()

    async def _send_msg(self, text):
        if self.send_message_callback:
            try:
                if asyncio.iscoroutinefunction(self.send_message_callback):
                    await self.send_message_callback(text)
                else:
                    self.send_message_callback(text)
            except Exception as e:
                logger.error(f"[DAEMON] Failed to send message: {e}")

    async def _run_loop(self):
        try:
            continue_token = ""
            while not self._stop_event.is_set():
                url = "https://commons.wikimedia.org/w/api.php"
                params = {
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": "Bangladesh",
                    "gsrnamespace": "6",
                    "prop": "imageinfo",
                    "iiprop": "url",
                    "format": "json"
                }
                if continue_token:
                    params["gsroffset"] = continue_token

                headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}

                try:
                    resp = await self.client.get(url, params=params, headers=headers)
                    if resp.status_code == 429:
                        logger.warning("[DAEMON] HTTP 429 (Rate Limit). Sleeping 5 hours.")
                        await self._send_msg("Quota/Rate limit hit. Sleeping 5 hours.")
                        await self._sleep_with_check(5 * 3600)
                        continue

                    data = resp.json()
                    if not data:
                        logger.warning("[DAEMON] Empty response from Wikimedia API.")
                        await self._sleep_with_check(10)
                        continue

                    query_data = data.get("query", {})
                    pages = query_data.get("pages", {})

                    continue_data = data.get("continue", {})
                    continue_token = continue_data.get("gsroffset", "")

                    if not pages:
                        await self._sleep_with_check(10)
                        continue

                    for page_id, page_info in pages.items():
                        if self._stop_event.is_set():
                            break

                        imageinfo = page_info.get("imageinfo", [])
                        if not imageinfo:
                            continue

                        img_url = imageinfo[0].get("url", "")
                        if not img_url:
                            continue

                        if not any(img_url.lower().endswith(ext) for ext in [".jpg", ".jpeg", ".png", ".webp"]):
                            continue

                        if img_url in self.seen_urls:
                            continue

                        self.seen_urls.add(img_url)
                        logger.info(f"[DAEMON] Processing new image: {img_url}")

                        # Process image
                        try:
                            img_resp = await self.client.get(img_url, headers=headers)
                            img_resp.raise_for_status()
                            img_bytes = img_resp.content
                            b64_data = base64.b64encode(img_bytes).decode("utf-8")

                            mime_type = "image/jpeg"
                            if img_url.lower().endswith(".png"): mime_type = "image/png"
                            elif img_url.lower().endswith(".webp"): mime_type = "image/webp"

                            prompt_text = (
                                "permission to run scripts to parse and surf\n"
                                "Please extract high-quality photos from Bangladesh from different angles "
                                "and detail the environment for a realistic scene setup."
                            )

                            # Gemini Vision
                            gemini_question = [
                                {"text": prompt_text},
                                {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                            ]
                            gemini_res = await ask_gemini(gemini_question, model="gemini-2.0-flash")

                            # Claude
                            claude_question = f"{prompt_text}\nImage URL: {img_url}"
                            claude_res = await ask_claude(claude_question, model="claude-3-opus-20240229")

                            # Check quota errors
                            error_msg = ""
                            if gemini_res.get("status") == "error":
                                error_msg += str(gemini_res.get("error", "")).lower()
                            if claude_res.get("status") == "error":
                                error_msg += str(claude_res.get("error", "")).lower()

                            if "quota" in error_msg or "429" in error_msg:
                                logger.warning("[DAEMON] Quota exceeded detected in AI worker. Sleeping 5 hours.")
                                await self._send_msg("AI Quota exhausted. Sleeping 5 hours.")
                                await self._sleep_with_check(5 * 3600)
                                break # break the loop to restart outer loop after sleep

                            gemini_text = gemini_res.get("text", "")
                            if gemini_text:
                                await self._send_msg(f"📷 [Gemini] Новое фото из Бангладеш:\n{img_url}\n\nОписание:\n{gemini_text[:1000]}")

                            claude_text = claude_res.get("text", "")
                            if claude_text:
                                await self._send_msg(f"📷 [Claude] Новое фото из Бангладеш:\n{img_url}\n\nОписание:\n{claude_text[:1000]}")

                            logger.info(f"[DAEMON] Successfully processed {img_url}")

                        except httpx.HTTPStatusError as e:
                            logger.error(f"[DAEMON] HTTP error fetching image: {e}")
                        except Exception as e:
                            logger.error(f"[DAEMON] Error processing image: {e}")

                        # Sleep between items
                        await self._sleep_with_check(5)

                except Exception as e:
                    logger.error(f"[DAEMON] Loop error: {e}")
                    await self._sleep_with_check(10)

        finally:
            logger.info("[DAEMON] Loop exited.")

    async def _sleep_with_check(self, delay: float):
        """Sleep with ability to be interrupted by stop_event."""
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=delay)
        except asyncio.TimeoutError:
            pass
