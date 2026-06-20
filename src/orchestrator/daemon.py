import asyncio
import logging
import httpx
from typing import Callable, Any
import base64
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback: Callable, send_photo_callback: Callable):
        self.send_message_callback = send_message_callback
        self.send_photo_callback = send_photo_callback
        self._stop_event = asyncio.Event()
        self._task = None
        self.client = None

    async def start(self):
        if self._task is not None and not self._task.done():
            logger.warning("ParserDaemon is already running.")
            return

        self._stop_event.clear()

        if getattr(self, 'client', None) is None or self.client.is_closed:
            self.client = httpx.AsyncClient(timeout=30.0)

        self._task = asyncio.create_task(self._run_loop())
        logger.info("ParserDaemon started.")

    async def stop(self):
        if self._task is None or self._task.done():
            return

        logger.info("Stopping ParserDaemon...")
        self._stop_event.set()
        await self._task

    async def _interruptible_sleep(self, duration: float):
        """Sleeps for the specified duration, but can be interrupted by the stop event."""
        interval = 0.5
        slept = 0.0
        while slept < duration:
            if self._stop_event.is_set():
                break
            await asyncio.sleep(interval)
            slept += interval

    async def _run_loop(self):
        seen_urls = set()
        continue_params = {}

        try:
            while not self._stop_event.is_set():
                url = "https://commons.wikimedia.org/w/api.php"
                params = {
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": "Bangladesh",
                    "gsrnamespace": "6",
                    "gsrlimit": "10",
                    "prop": "imageinfo",
                    "iiprop": "url",
                    "format": "json"
                }
                params.update(continue_params)

                headers = {'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'}

                try:
                    response = await self.client.get(url, params=params, headers=headers, timeout=30.0)
                    response.raise_for_status()
                    data = response.json()
                except Exception as e:
                    logger.error(f"Error querying Wikimedia API: {e}")
                    await self._interruptible_sleep(10.0)
                    continue

                if not data:
                    await self._interruptible_sleep(10.0)
                    continue

                pages = data.get("query", {}).get("pages", {})
                for page_id, page_info in pages.items():
                    if self._stop_event.is_set():
                        break

                    image_info = page_info.get("imageinfo", [])
                    if not image_info:
                        continue

                    image_url = image_info[0].get("url")
                    if not image_url or image_url in seen_urls:
                        continue

                    seen_urls.add(image_url)
                    logger.info(f"Found image URL: {image_url}")

                    try:
                        ext = image_url.split('.')[-1].lower()
                        mime_type = "image/jpeg"
                        if ext in ["png", "jpg", "jpeg", "webp"]:
                            mime_type = f"image/{'jpeg' if ext == 'jpg' else ext}"

                        img_response = await self.client.get(image_url, timeout=30.0)
                        img_response.raise_for_status()
                        b64_data = base64.b64encode(img_response.content).decode("utf-8")

                        gemini_prompt = "Опиши подробно, что ты видишь на этом фото, с максимальной детализацией окружения."
                        gemini_payload = [
                            gemini_prompt,
                            {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                        ]

                        try:
                            gemini_result = await asyncio.wait_for(
                                ask_gemini(gemini_payload, model="gemini-2.0-flash"),
                                timeout=60.0
                            )
                        except asyncio.TimeoutError:
                            logger.error("Timeout connecting to Gemini")
                            continue

                        if gemini_result.get("status") == "error":
                            error_msg = str(gemini_result.get("error", ""))
                            if "429" in error_msg or "quota" in error_msg.lower():
                                logger.warning("Quota reached for Gemini. Sleeping for 5 hours.")
                                await self._interruptible_sleep(5 * 3600)
                            continue

                        raw_description = gemini_result.get("text", "")
                        if not raw_description:
                            continue

                        claude_prompt = f"На основе этого описания фото из Бангладеш составь подробный отчет для постановки реалистичной сцены: {raw_description}"

                        try:
                            claude_result = await asyncio.wait_for(
                                ask_claude(claude_prompt, model="claude-opus"),
                                timeout=60.0
                            )
                        except asyncio.TimeoutError:
                            logger.error("Timeout connecting to Claude")
                            continue

                        if claude_result.get("status") == "error":
                            error_msg = str(claude_result.get("error", ""))
                            if "429" in error_msg or "quota" in error_msg.lower():
                                logger.warning("Quota reached for Claude. Sleeping for 5 hours.")
                                await self._interruptible_sleep(5 * 3600)
                            continue

                        final_report = claude_result.get("text", "")
                        if final_report:
                            await self.send_photo_callback(image_url)
                            try:
                                await self.send_message_callback(final_report, parse_mode="Markdown")
                            except Exception as e:
                                logger.error(f"Markdown error sending to Telegram: {e}. Falling back to plain text.")
                                await self.send_message_callback(final_report)

                    except Exception as e:
                        logger.error(f"Error processing image {image_url}: {e}")


                continue_data = data.get("continue")
                if continue_data:
                    continue_params = continue_data
                else:
                    logger.info("Wikimedia pagination ended. Resetting search.")
                    continue_params = {}
                    seen_urls.clear()
                    await self._interruptible_sleep(60.0)

                await self._interruptible_sleep(5.0)

        except Exception as e:
            logger.error(f"ParserDaemon loop encountered an error: {e}")
        finally:
            if self.client and not self.client.is_closed:
                await self.client.aclose()
            logger.info("ParserDaemon stopped gracefully.")
