import asyncio
import logging
import httpx
from typing import Callable, Optional
from src.worker.vision import process_image_from_bytes

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback: Callable[[str], None]):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task: Optional[asyncio.Task] = None
        self.seen_urls = set()

    def start(self):
        if self._task is None:
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_loop())
            logger.info("ParserDaemon started.")

    def stop(self):
        if self._task is not None:
            self._stop_event.set()
            self._task.cancel()
            self._task = None
            logger.info("ParserDaemon stopped.")

    async def _send_chunked_message(self, text: str):
        chunk_size = 4000
        for i in range(0, len(text), chunk_size):
            chunk = text[i:i + chunk_size]
            try:
                if asyncio.iscoroutinefunction(self.send_message_callback):
                    await self.send_message_callback(chunk)
                else:
                    self.send_message_callback(chunk)
            except Exception as e:
                logger.error(f"Failed to send message chunk: {e}")

    async def _run_loop(self):
        try:
            gsroffset = 0
            prompt = (
                "Подробно опиши это фото из Бангладеш для постановки сцены, "
                "максимально приближенной к реальности. Обрати внимание на окружение, "
                "освещение, предметы, людей и атмосферу."
            )

            async with httpx.AsyncClient(timeout=30.0) as client:
                while not self._stop_event.is_set():
                    try:
                        url = "https://commons.wikimedia.org/w/api.php"
                        params = {
                            "action": "query",
                            "generator": "search",
                            "gsrsearch": "Bangladesh",
                            "gsrnamespace": "6",
                            "gsroffset": gsroffset,
                            "prop": "imageinfo",
                            "iiprop": "url",
                            "format": "json"
                        }
                        headers = {
                            "User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"
                        }

                        response = await asyncio.wait_for(
                            client.get(url, params=params, headers=headers),
                            timeout=30.0
                        )
                        response.raise_for_status()
                        data = response.json()

                        pages = data.get("query", {}).get("pages", {})
                        if not pages:
                            logger.info("No more images found, resetting offset.")
                            gsroffset = 0
                            continue

                        # Update offset for next iteration
                        if "continue" in data and "gsroffset" in data["continue"]:
                            gsroffset = data["continue"]["gsroffset"]
                        else:
                            gsroffset = 0

                        for page_id, page_info in pages.items():
                            if self._stop_event.is_set():
                                break

                            image_info = page_info.get("imageinfo", [])
                            if not image_info:
                                continue

                            image_url = image_info[0].get("url")
                            if not image_url or image_url in self.seen_urls:
                                continue

                            ext = image_url.lower().split(".")[-1]
                            if ext not in ["jpg", "jpeg", "png", "webp"]:
                                continue

                            self.seen_urls.add(image_url)

                            # Download image
                            try:
                                img_resp = await asyncio.wait_for(
                                    client.get(image_url, headers=headers),
                                    timeout=60.0
                                )
                                img_resp.raise_for_status()
                                image_bytes = img_resp.content
                                filename = image_url.split("/")[-1]
                            except Exception as e:
                                logger.error(f"Failed to download image {image_url}: {e}")
                                continue

                            # Process with Gemini
                            result = await asyncio.wait_for(
                                process_image_from_bytes(image_bytes, filename, prompt),
                                timeout=120.0
                            )

                            if result.get("status") == "error":
                                error_text = result.get("error", "").lower()
                                if "429" in error_text or "quota" in error_text:
                                    msg = "⚠️ Quota exhausted. Sleeping for 5 hours."
                                    logger.warning(msg)
                                    await self._send_chunked_message(msg)
                                    try:
                                        await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                                    except asyncio.TimeoutError:
                                        pass
                                    continue
                                else:
                                    logger.error(f"Error processing image {image_url}: {error_text}")
                                    continue

                            description = result.get("text", "")
                            message = f"📸 **New Bangladesh Photo**\n[Image Link]({image_url})\n\n**Description:**\n{description}"
                            await self._send_chunked_message(message)

                            # Small sleep between processing to avoid rapid API hits
                            try:
                                await asyncio.wait_for(self._stop_event.wait(), timeout=5)
                            except asyncio.TimeoutError:
                                pass

                    except asyncio.TimeoutError:
                        logger.warning("Timeout during API query or processing.")
                    except Exception as e:
                        logger.error(f"Error in Daemon loop: {e}")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=60)
                        except asyncio.TimeoutError:
                            pass
        except asyncio.CancelledError:
            logger.info("Daemon loop cancelled.")
            await self._send_chunked_message("🔴 Парсинг остановлен.")
        finally:
            self._task = None
