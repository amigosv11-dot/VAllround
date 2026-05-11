import asyncio
import logging
import httpx
from typing import Callable
from src.worker.claude_worker import ask_claude_vision
from src.worker.vision import process_image_from_bytes, VISION_MODEL

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback: Callable = None):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._stop_event.set() # stopped by default
        self._task = None
        self.seen_urls = set()

    async def _send_message(self, text: str):
        if self.send_message_callback:
            try:
                await self.send_message_callback(text)
            except Exception as e:
                logger.error(f"Failed to send message via callback: {e}")

    def start(self):
        if self._task is None:
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_loop())
            return "✅ Парсер запущен."
        return "⚠️ Парсер уже работает."

    async def stop(self):
        if self._task is not None:
            self._stop_event.set()
            # wait a bit for it to cancel/stop gracefully
            await asyncio.sleep(0)
            self._task.cancel()
            self._task = None
            return "🛑 Парсер остановлен."
        return "⚠️ Парсер не был запущен."

    async def _run_loop(self):
        await self._send_message("🚀 Daemon loop started. Will continuously parse images.")
        try:
            while not self._stop_event.is_set():
                try:
                    await self._parse_cycle()
                except Exception as e:
                    logger.error(f"Error in parse cycle: {e}")
                    await asyncio.sleep(60) # brief sleep on general error before retrying
        except asyncio.CancelledError:
            logger.info("Daemon task cancelled.")
        finally:
            await self._send_message("🛑 Daemon loop gracefully stopped.")
            self._task = None
            self._stop_event.set()

    async def _parse_cycle(self):
        url = "https://commons.wikimedia.org/w/api.php"
        headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}
        params = {
            "action": "query",
            "generator": "search",
            "gsrsearch": "filetype:bitmap",
            "gsrnamespace": "6",
            "prop": "imageinfo",
            "iiprop": "url|size|mime",
            "format": "json",
            "gsrlimit": "10"
        }

        # Keep going until exhausted or stopped
        while not self._stop_event.is_set():
            async with httpx.AsyncClient() as client:
                resp = await client.get(url, params=params, headers=headers)
                if resp.status_code != 200:
                    logger.error("Failed to fetch from Wikimedia Commons.")
                    await asyncio.sleep(60)
                    continue

                data = resp.json()
                pages = data.get("query", {}).get("pages", {})

                if not pages:
                    logger.info("No pages found, ending cycle.")
                    break

                for page_id, page_data in pages.items():
                    if self._stop_event.is_set():
                        break

                    imageinfo = page_data.get("imageinfo", [])
                    if not imageinfo:
                        continue

                    img_url = imageinfo[0].get("url")
                    mime = imageinfo[0].get("mime")

                    if not img_url or img_url in self.seen_urls:
                        continue

                    if mime not in ["image/jpeg", "image/png", "image/webp"]:
                        continue

                    self.seen_urls.add(img_url)
                    logger.info(f"Downloading image: {img_url}")

                    try:
                        img_resp = await client.get(img_url, headers=headers, timeout=30.0)
                        if img_resp.status_code != 200:
                            continue
                        img_bytes = img_resp.content
                    except Exception as e:
                        logger.error(f"Failed to download image {img_url}: {e}")
                        continue

                    # Call Claude
                    try:
                        claude_resp = await asyncio.wait_for(
                            ask_claude_vision("Опиши подробно это изображение.", img_bytes, mime, "claude-3-opus-20240229"),
                            timeout=300
                        )
                    except asyncio.TimeoutError:
                        logger.error("Claude request timed out.")
                        claude_resp = {"status": "error", "error": "timeout"}
                    except Exception as e:
                        logger.error(f"Claude request failed: {e}")
                        claude_resp = {"status": "error", "error": str(e)}

                    if claude_resp.get("status") == "error" and ("quota" in str(claude_resp.get("error", "")).lower() or "429" in str(claude_resp.get("error", ""))):
                        await self._handle_quota_exhausted("Claude")
                        return

                    # Call Gemini
                    try:
                        gemini_resp = await asyncio.wait_for(
                            process_image_from_bytes(img_bytes, mime, "Опиши подробно это изображение."),
                            timeout=300
                        )
                    except asyncio.TimeoutError:
                        logger.error("Gemini request timed out.")
                        gemini_resp = {"status": "error", "error": "timeout"}
                    except Exception as e:
                        logger.error(f"Gemini request failed: {e}")
                        gemini_resp = {"status": "error", "error": str(e)}

                    if gemini_resp.get("status") == "error" and ("quota" in str(gemini_resp.get("error", "")).lower() or "429" in str(gemini_resp.get("error", ""))):
                        await self._handle_quota_exhausted("Gemini")
                        return

                if "continue" in data:
                    params.update(data["continue"])
                else:
                    break

    async def _handle_quota_exhausted(self, model_name: str):
        msg = f"⚠️ Квота исчерпана для {model_name}. Приостанавливаю работу на 5 часов."
        logger.warning(msg)
        await self._send_message(msg)
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=18000) # 5 hours
        except asyncio.TimeoutError:
            pass # 5 hours passed
