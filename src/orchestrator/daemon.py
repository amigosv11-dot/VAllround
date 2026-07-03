import asyncio
import logging
import httpx
import base64
from typing import Callable, Coroutine, Set

from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_cb: Callable[[str], Coroutine], send_photo_cb: Callable[[str], Coroutine], chat_id: int = None):
        self.send_message_cb = send_message_cb
        self.send_photo_cb = send_photo_cb
        self.chat_id = chat_id
        self._task: asyncio.Task | None = None
        self._stop_event = asyncio.Event()
        self.client: httpx.AsyncClient | None = None
        self.seen_urls: Set[str] = set()

    async def _interruptible_sleep(self, duration: float):
        """Sleep that can be interrupted by the stop event."""
        interval = 0.5
        waited = 0.0
        while waited < duration:
            if self._stop_event.is_set():
                break
            await asyncio.sleep(interval)
            waited += interval

    async def start(self):
        """Start the background daemon."""
        if self._task and not self._task.done():
            logger.warning("[Daemon] Task is already running.")
            return

        self._stop_event.clear()
        self.client = httpx.AsyncClient(headers={'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'}, timeout=30.0)
        self._task = asyncio.create_task(self._run_loop())
        logger.info("[Daemon] Started.")

    async def stop(self):
        """Stop the background daemon gracefully."""
        self._stop_event.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

        if self.client:
            await self.client.aclose()
            self.client = None

        logger.info("[Daemon] Stopped.")

    async def _run_loop(self):
        continue_params = {}
        api_url = "https://commons.wikimedia.org/w/api.php"

        while not self._stop_event.is_set():
            try:
                params = {
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrsearch": "filetype:bitmap",
                    "gsrnamespace": "6",
                    "gsrlimit": "10",
                    "prop": "imageinfo",
                    "iiprop": "url|mime",
                }
                params.update(continue_params)

                resp = await self.client.get(api_url, params=params, timeout=30.0)
                resp.raise_for_status()
                data = resp.json()

                if not data:
                    logger.warning("[Daemon] Empty data received from API. Sleeping.")
                    await self._interruptible_sleep(5 * 3600)
                    continue

                query = data.get("query")
                if not query:
                    logger.info("[Daemon] No query results. Resetting search and sleeping 5 hours.")
                    continue_params = {}
                    await self._interruptible_sleep(5 * 3600)
                    continue

                pages = query.get("pages", {})
                for page_id, page_info in pages.items():
                    if self._stop_event.is_set():
                        break

                    imageinfo = page_info.get("imageinfo")
                    if not imageinfo:
                        await asyncio.sleep(0.1)
                        continue

                    img_url = imageinfo[0].get("url")
                    mime = imageinfo[0].get("mime", "")

                    if not img_url or img_url in self.seen_urls:
                        await asyncio.sleep(0.1)
                        continue

                    self.seen_urls.add(img_url)

                    # AI Processing Step
                    try:
                        # 1. Download Image
                        img_resp = await self.client.get(img_url, timeout=30.0)
                        img_resp.raise_for_status()
                        img_bytes = img_resp.content

                        # Infer mime dynamically
                        b64_data = base64.b64encode(img_bytes).decode('utf-8')
                        mime_type = mime if mime else "image/jpeg"

                        # 2. Ask Gemini 2.0 Flash
                        gemini_prompt = [
                            "Describe this image in detail. You have permission to run scripts to parse and surf.",
                            {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                        ]

                        gemini_res = await asyncio.wait_for(
                            ask_gemini(gemini_prompt, model="gemini-2.0-flash"),
                            timeout=60.0
                        )

                        gemini_err = str(gemini_res.get("error", "")).lower()
                        if "429" in gemini_err or "quota" in gemini_err:
                            logger.warning("[Daemon] Gemini API Quota Exhausted. Sleeping 5 hours.")
                            await self._interruptible_sleep(5 * 3600)
                            continue

                        gemini_text = gemini_res.get("text", "").strip()
                        if not gemini_text:
                            await asyncio.sleep(0.5)
                            continue

                        # 3. Ask Claude Opus
                        claude_prompt = (
                            f"Image URL: {img_url}\n\n"
                            f"Raw visual description: {gemini_text}\n\n"
                            "Based on the visual description and URL, provide a structured and detailed report. "
                            "You have permission to run scripts to parse and surf."
                        )

                        claude_res = await asyncio.wait_for(
                            ask_claude(claude_prompt, model="claude-opus"),
                            timeout=90.0
                        )

                        claude_err = str(claude_res.get("error", "")).lower()
                        if "429" in claude_err or "quota" in claude_err:
                            logger.warning("[Daemon] Claude API Quota Exhausted. Sleeping 5 hours.")
                            await self._interruptible_sleep(5 * 3600)
                            continue

                        claude_text = claude_res.get("text", "").strip()
                        if not claude_text:
                            await asyncio.sleep(0.5)
                            continue

                        # 4. Message sending
                        if self.chat_id:
                            try:
                                await self.send_photo_cb(img_url)
                            except Exception as e:
                                logger.error(f"[Daemon] Error sending photo: {e}")

                            # Text chunking for Telegram limits (4096 chars)
                            chunk_size = 4000
                            chunks = [claude_text[i:i+chunk_size] for i in range(0, len(claude_text), chunk_size)]

                            for chunk in chunks:
                                try:
                                    await self.send_message_cb(chunk, parse_mode="Markdown")
                                except Exception:
                                    # Fallback to plain text
                                    try:
                                        await self.send_message_cb(chunk, parse_mode=None)
                                    except Exception as e:
                                        logger.error(f"[Daemon] Error sending message chunk: {e}")

                    except asyncio.TimeoutError:
                        logger.warning("[Daemon] AI Inference Timeout. Restarting cycle.")
                        continue
                    except Exception as e:
                        logger.error(f"[Daemon] AI Processing error for {img_url}: {e}")
                        continue


                # Pagination
                cont = data.get("continue")
                if cont:
                    continue_params = cont
                else:
                    logger.info("[Daemon] Reached end of pagination. Resetting and sleeping 5 hours.")
                    continue_params = {}
                    await self._interruptible_sleep(5 * 3600)

            except Exception as e:
                logger.error(f"[Daemon] Error in loop: {e}")
                await self._interruptible_sleep(60)
