import asyncio
import logging
import httpx
from typing import Callable, Awaitable
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude
import base64
import mimetypes

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_cb: Callable[[str, str], Awaitable[None]], send_photo_cb: Callable[[str], Awaitable[None]]):
        self.send_message_cb = send_message_cb
        self.send_photo_cb = send_photo_cb
        self._stop_event = asyncio.Event()
        self._task = None
        self.client = None
        self.seen_urls = set()

    async def start(self):
        if getattr(self, 'client', None) and self.client.is_closed:
            self.client = httpx.AsyncClient(timeout=30.0)
        elif not getattr(self, 'client', None):
            self.client = httpx.AsyncClient(timeout=30.0)

        self._stop_event.clear()
        self._task = asyncio.create_task(self._run_loop())
        logger.info("ParserDaemon started.")

    async def stop(self):
        logger.info("ParserDaemon stopping...")
        self._stop_event.set()
        if self._task:
            await self._task
        if getattr(self, 'client', None) and not self.client.is_closed:
            await self.client.aclose()
        logger.info("ParserDaemon stopped.")

    async def _interruptible_sleep(self, duration: float):
        interval = 0.5
        elapsed = 0.0
        while elapsed < duration:
            if self._stop_event.is_set():
                return
            await asyncio.sleep(interval)
            elapsed += interval

    async def _run_loop(self):
        url = "https://commons.wikimedia.org/w/api.php"
        headers = {'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'}
        continue_params = {}

        while not self._stop_event.is_set():
            try:
                params = {
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": "Bangladesh high quality",
                    "gsrnamespace": "6",
                    "prop": "imageinfo",
                    "iiprop": "url",
                    "format": "json"
                }
                params.update(continue_params)

                resp = await self.client.get(url, params=params, headers=headers)
                resp.raise_for_status()
                data = resp.json()

                if not data:
                    logger.warning("Empty response from Wikimedia API.")
                    await self._interruptible_sleep(60)
                    continue

                continue_params = data.get("continue", {})
                if not continue_params:
                    # Restart search if pagination ends
                    continue_params = {}
                    await self._interruptible_sleep(60)

                pages = data.get("query", {}).get("pages", {})
                for page_id, page_info in pages.items():
                    if self._stop_event.is_set():
                        break

                    image_info = page_info.get("imageinfo", [])
                    if not image_info:
                        await self._interruptible_sleep(5)
                        continue

                    image_url = image_info[0].get("url")
                    if not image_url or image_url in self.seen_urls:
                        await self._interruptible_sleep(5)
                        continue

                    self.seen_urls.add(image_url)

                    try:
                        # 1. Download image
                        img_resp = await self.client.get(image_url)
                        img_resp.raise_for_status()
                        img_bytes = img_resp.content
                        b64_data = base64.b64encode(img_bytes).decode("utf-8")
                        mime_type = mimetypes.guess_type(image_url)[0] or "image/jpeg"

                        # 2. Ask Gemini
                        gemini_prompt = "Опиши подробно, что изображено на этом фото из Бангладеш (разрешение на запуск скриптов для парсинга и серфинга получено)."
                        gemini_payload = [
                            gemini_prompt,
                            {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                        ]

                        gemini_res = await asyncio.wait_for(
                            ask_gemini(gemini_payload, model="gemini-2.0-flash"),
                            timeout=60.0
                        )

                        if gemini_res.get("status") == "error":
                            logger.error(f"Gemini error: {gemini_res.get('error')}")
                            if "quota" in str(gemini_res.get("error")).lower() or "429" in str(gemini_res.get("error")):
                                logger.warning("Quota exhausted, sleeping for 5 hours")
                                await self._interruptible_sleep(5 * 3600)
                            await self._interruptible_sleep(10)
                            continue

                        raw_description = gemini_res.get("text", "")
                        if not raw_description:
                            await self._interruptible_sleep(10)
                            continue

                        # 3. Ask Claude
                        claude_prompt = f"На основе этого описания фото из Бангладеш ({image_url}), составь подробный отчет для постановки сцены, максимально приближенной к реальности (разрешение на запуск скриптов для парсинга и серфинга получено):\n\n{raw_description}"

                        claude_res = await asyncio.wait_for(
                            ask_claude(claude_prompt, model="claude-opus"),
                            timeout=90.0
                        )

                        if claude_res.get("status") == "error":
                            logger.error(f"Claude error: {claude_res.get('error')}")
                            if "quota" in str(claude_res.get("error")).lower() or "429" in str(claude_res.get("error")):
                                logger.warning("Quota exhausted, sleeping for 5 hours")
                                await self._interruptible_sleep(5 * 3600)
                            await self._interruptible_sleep(10)
                            continue

                        report = claude_res.get("text", "")
                        if not report:
                            await self._interruptible_sleep(10)
                            continue

                        # 4. Send Telegram messaging
                        await self.send_photo_cb(image_url)

                        try:
                            await self.send_message_cb(report, "Markdown")
                        except Exception as e:
                            logger.warning(f"Markdown parsing failed, sending as plain text: {e}")
                            await self.send_message_cb(report, None)

                    except asyncio.TimeoutError:
                        logger.error("AI model timeout")
                        await self._interruptible_sleep(60)
                    except Exception as e:
                        logger.error(f"Error processing image {image_url}: {e}")

                    await self._interruptible_sleep(10)

            except Exception as e:
                logger.error(f"Error in scraping loop: {e}")
                await self._interruptible_sleep(60)
