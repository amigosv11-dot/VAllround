import asyncio
import httpx
import logging
from src.worker.vision import process_image_from_bytes

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None

    def start(self):
        if self._task is None:
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_loop())
            logger.info("ParserDaemon started.")

    def stop(self):
        self._stop_event.set()
        if self._task:
            self._task.cancel()
        logger.info("ParserDaemon stopped.")

    async def _run_loop(self):
        offset = 0
        seen_urls = set()
        search_query = "Bangladesh landscape OR Bangladesh street OR Bangladesh village"
        prompt = (
            "Опиши подробно окружение для постановки сцены, как будто ты реквизитор. "
            "Опиши сцену максимально приближенно к реальности. "
            "Рассмотри все детали."
        )

        try:
            async with httpx.AsyncClient() as client:
                while not self._stop_event.is_set():
                    try:
                        # Fetch images from Wikimedia Commons
                        url = "https://commons.wikimedia.org/w/api.php"
                        params = {
                            "action": "query",
                            "format": "json",
                            "generator": "search",
                            "gsrsearch": search_query,
                            "gsrnamespace": "6",
                            "gsrlimit": "5",
                            "gsroffset": offset,
                            "prop": "imageinfo",
                            "iiprop": "url"
                        }
                        headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}

                        resp = await client.get(url, params=params, headers=headers)
                        if resp.status_code == 429:
                            logger.warning("Quota exhausted (429 HTTP). Sleeping for 5 hours.")
                            await self._sleep_with_check(5 * 3600)
                            continue

                        data = resp.json()
                        pages = data.get("query", {}).get("pages", {})

                        if not pages:
                            offset = 0
                            continue

                        for page_id, page_info in pages.items():
                            if self._stop_event.is_set():
                                break

                            image_info = page_info.get("imageinfo", [{}])[0]
                            image_url = image_info.get("url")
                            title = page_info.get("title", "image.jpg")

                            if not image_url or not any(title.lower().endswith(ext) for ext in [".jpg", ".jpeg", ".png", ".webp"]):
                                continue

                            if image_url in seen_urls:
                                continue

                            seen_urls.add(image_url)

                            # Fetch image bytes
                            img_resp = await client.get(image_url, headers=headers)
                            if img_resp.status_code != 200:
                                continue

                            # Process image with Gemini
                            try:
                                result = await asyncio.wait_for(
                                    process_image_from_bytes(img_resp.content, title, prompt),
                                    timeout=300
                                )

                                if result.get("status") == "error":
                                    err_msg = result.get("error", "").lower()
                                    if "quota" in err_msg or "429" in err_msg:
                                        logger.warning("Quota exhausted from Gemini. Sleeping for 5 hours.")
                                        await self._sleep_with_check(5 * 3600)
                                        break # break to refetch after sleep

                                if result.get("status") == "ok" and result.get("text"):
                                    message = f"📸 **{title}**\n\n[Original Image]({image_url})\n\n{result['text']}"
                                    try:
                                        await self.send_message_callback(message)
                                    except Exception as e:
                                        logger.error(f"Error sending message callback: {e}")

                            except asyncio.TimeoutError:
                                logger.warning(f"Timeout processing image {title}")

                        # Pagination logic
                        if "continue" in data and "gsroffset" in data["continue"]:
                            offset = data["continue"]["gsroffset"]
                        else:
                            offset = 0

                        # Small delay between batches to avoid spamming APIs
                        await self._sleep_with_check(10)

                    except httpx.HTTPError as e:
                        logger.error(f"HTTP Error: {e}")
                        await self._sleep_with_check(60)
                    except Exception as e:
                        if isinstance(e, asyncio.CancelledError):
                            raise
                        logger.error(f"Error in Daemon loop: {e}")
                        await self._sleep_with_check(60)

        except asyncio.CancelledError:
            logger.info("Daemon loop cancelled.")
        finally:
            self._task = None

    async def _sleep_with_check(self, seconds: int):
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            pass
