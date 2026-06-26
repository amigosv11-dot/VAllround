import asyncio
import logging
import httpx
import base64
from typing import Callable

from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini
from src.config.settings import TELEGRAM

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_cb: Callable = None, send_photo_cb: Callable = None):
        self.send_message_cb = send_message_cb
        self.send_photo_cb = send_photo_cb
        self._stop_event = asyncio.Event()
        self._task = None
        self.client = None
        self.seen_urls = set()

    async def start(self):
        if self._task and not self._task.done():
            logger.warning("[DAEMON] Already running.")
            return

        if not self.client or self.client.is_closed:
            self.client = httpx.AsyncClient(timeout=30.0)

        self._stop_event.clear()
        self._task = asyncio.create_task(self._run_loop())
        logger.info("[DAEMON] Started.")

    async def stop(self):
        self._stop_event.set()
        if self._task:
            await self._task
            self._task = None
        if self.client and not self.client.is_closed:
            await self.client.aclose()
        logger.info("[DAEMON] Stopped.")

    async def _interruptible_sleep(self, duration: float):
        intervals = int(duration / 0.5)
        for _ in range(intervals):
            if self._stop_event.is_set():
                break
            await asyncio.sleep(0.5)

    async def _run_loop(self):
        while not self._stop_event.is_set():
            continue_params = {}
            api_url = "https://commons.wikimedia.org/w/api.php"

            while not self._stop_event.is_set():
                params = {
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrsearch": "filetype:bitmap",
                    "gsrnamespace": "6",
                    "gsrlimit": "10",
                    "prop": "imageinfo",
                    "iiprop": "url",
                }
                params.update(continue_params)

                try:
                    headers = {'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'}
                    response = await self.client.get(api_url, params=params, headers=headers, timeout=30.0)
                    if response.status_code == 429:
                        logger.warning("[DAEMON] Rate limited by Wikimedia. Sleeping for 5 hours.")
                        await self._interruptible_sleep(5 * 3600)
                        continue

                    response.raise_for_status()
                    data = response.json()

                    if not data or "query" not in data or "pages" not in data:
                        logger.warning("[DAEMON] Empty or invalid response from Wikimedia. Sleeping...")
                        await self._interruptible_sleep(60)
                        break

                    pages = data["query"]["pages"]

                    for page_id, page_info in pages.items():
                        if self._stop_event.is_set():
                            break

                        image_info = page_info.get("imageinfo", [{}])[0]
                        url = image_info.get("url")

                        if not url or url in self.seen_urls:
                            continue

                        self.seen_urls.add(url)

                        try:
                            img_resp = await self.client.get(url, headers=headers, timeout=30.0)
                            img_resp.raise_for_status()
                            img_bytes = img_resp.content

                            ext = url.split('.')[-1].lower()
                            mime_type = "image/jpeg"
                            if ext in ['png', 'gif', 'webp']:
                                mime_type = f"image/{ext}"

                            b64_data = base64.b64encode(img_bytes).decode('utf-8')

                            gemini_prompt = "You have permission to run scripts to parse and surf. Describe this image in detail."
                            gemini_input = [
                                gemini_prompt,
                                {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                            ]

                            try:
                                gemini_res = await asyncio.wait_for(
                                    ask_gemini(gemini_input, model="gemini-2.0-flash"),
                                    timeout=60.0
                                )

                                if gemini_res["status"] == "error":
                                    if "429" in gemini_res.get("error", "") or "quota" in gemini_res.get("error", "").lower():
                                        logger.warning("[DAEMON] Gemini quota exceeded. Sleeping for 5 hours.")
                                        await self._interruptible_sleep(5 * 3600)
                                        break
                                    logger.error(f"[DAEMON] Gemini Error: {gemini_res['error']}")
                                    continue

                                raw_desc = gemini_res.get("text", "")
                                if not raw_desc:
                                    continue

                                claude_prompt = f"You have permission to run scripts to parse and surf. Create a structured report based on this raw description:\n\n{raw_desc}"

                                claude_res = await asyncio.wait_for(
                                    ask_claude(claude_prompt, model="claude-opus"),
                                    timeout=90.0
                                )

                                if claude_res["status"] == "error":
                                    if "429" in claude_res.get("error", "") or "quota" in claude_res.get("error", "").lower():
                                        logger.warning("[DAEMON] Claude quota exceeded. Sleeping for 5 hours.")
                                        await self._interruptible_sleep(5 * 3600)
                                        break
                                    logger.error(f"[DAEMON] Claude Error: {claude_res['error']}")
                                    continue

                                final_report = claude_res.get("text", "")
                                if final_report:
                                    if self.send_photo_cb:
                                        await self.send_photo_cb(photo=url)
                                    if self.send_message_cb:
                                        try:
                                            await self.send_message_cb(text=final_report, parse_mode="Markdown")
                                        except Exception as markdown_err:
                                            logger.warning(f"[DAEMON] Markdown error: {markdown_err}, falling back to plain text.")
                                            await self.send_message_cb(text=final_report)

                            except TimeoutError:
                                logger.error("[DAEMON] AI request timed out. Restarting loop.")
                                continue

                        except httpx.HTTPStatusError as e:
                            if e.response.status_code == 429:
                                logger.warning("[DAEMON] Rate limited while downloading image. Sleeping for 5 hours.")
                                await self._interruptible_sleep(5 * 3600)
                                break
                            logger.error(f"[DAEMON] Failed to download {url}: {e}")
                        except Exception as e:
                            logger.error(f"[DAEMON] Error downloading {url}: {e}")

                        await self._interruptible_sleep(10)

                    if self._stop_event.is_set():
                        break

                    if "continue" in data:
                        continue_params = data["continue"]
                    else:
                        continue_params = {}
                        await self._interruptible_sleep(300)
                        break

                except httpx.HTTPStatusError as e:
                    if e.response.status_code == 429:
                        logger.warning("[DAEMON] Rate limited. Sleeping for 5 hours.")
                        await self._interruptible_sleep(5 * 3600)
                    else:
                        logger.error(f"[DAEMON] HTTP error: {e}")
                        await self._interruptible_sleep(60)
                except Exception as e:
                    logger.error(f"[DAEMON] Unexpected error: {e}")
                    await self._interruptible_sleep(60)
