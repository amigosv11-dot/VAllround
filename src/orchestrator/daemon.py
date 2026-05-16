import asyncio
import logging
import httpx
from src.worker.vision import process_image_from_bytes
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None
        self.seen_urls = set()
        self.offset = 0

    async def start(self):
        if self._task is None:
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_loop())
            logger.info("ParserDaemon started")

    async def stop(self):
        if self._task is not None:
            self._stop_event.set()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            finally:
                self._task = None
            logger.info("ParserDaemon stopped")

    async def _send_message(self, text):
        if self.send_message_callback:
            try:
                await self.send_message_callback(text)
            except Exception as e:
                logger.error(f"Error sending message: {e}")

    async def _run_loop(self):
        # Notify start
        await self._send_message("🟢 Демон парсинга Бангладеш запущен.")
        try:
            while not self._stop_event.is_set():
                try:
                    await self._process_batch()
                except Exception as e:
                    error_str = str(e).lower()
                    if "429" in error_str or "quota" in error_str:
                        logger.warning(f"Quota exhausted, sleeping 5 hours: {e}")
                        await self._send_message("⏳ Квота API исчерпана, сплю 5 часов.")
                        await self._sleep_cancellable(5 * 3600)
                    else:
                        logger.error(f"Error in daemon loop: {e}")
                        await self._sleep_cancellable(60)
                finally:
                    # Inner loop sleep
                    await self._sleep_cancellable(10)
        except asyncio.CancelledError:
            pass
        finally:
            await self._send_message("🔴 Демон парсинга остановлен.")

    async def _sleep_cancellable(self, duration: int):
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=duration)
        except asyncio.TimeoutError:
            pass

    async def _process_batch(self):
        async with httpx.AsyncClient(timeout=30.0) as client:
            url = "https://commons.wikimedia.org/w/api.php"
            params = {
                "action": "query",
                "generator": "search",
                "gsrsearch": "Bangladesh",
                "gsrnamespace": "6",
                "gsrlimit": "5",
                "prop": "imageinfo",
                "iiprop": "url",
                "format": "json",
                "gsroffset": str(self.offset)
            }
            headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}

            resp = await client.get(url, params=params, headers=headers)
            resp.raise_for_status()
            data = resp.json()

            continue_data = data.get("continue", {})
            self.offset = continue_data.get("gsroffset", self.offset + 5)

            pages = data.get("query", {}).get("pages", {})

            for page_id, page_data in pages.items():
                if self._stop_event.is_set():
                    break

                imageinfo = page_data.get("imageinfo", [])
                if not imageinfo:
                    continue

                img_url = imageinfo[0].get("url", "")
                if not img_url or img_url in self.seen_urls:
                    continue

                self.seen_urls.add(img_url)

                ext = img_url.split(".")[-1].lower()
                if ext not in ["jpg", "jpeg", "png", "webp"]:
                    continue

                mime_type = f"image/{ext}" if ext != "jpg" else "image/jpeg"

                # Fetch image bytes
                img_resp = await client.get(img_url)
                img_resp.raise_for_status()
                image_bytes = img_resp.content

                prompt = "Подробно опиши это фото из Бангладеш с учетом ракурса и окружения для постановки реалистичной сцены."

                # Ask Gemini with timeout
                vision_result = await asyncio.wait_for(
                    process_image_from_bytes(image_bytes, mime_type, prompt),
                    timeout=300
                )

                if vision_result.get("status") == "error":
                    raise Exception(vision_result.get("error", "Vision Error"))

                description = vision_result.get("text", "")
                if not description:
                    continue

                # Refine with Claude with timeout
                claude_prompt = f"Отформатируй и улучши это описание для постановщика сцен: {description}"
                claude_result = await asyncio.wait_for(
                    ask_claude(claude_prompt),
                    timeout=300
                )

                final_text = claude_result.get("text", description)
                if claude_result.get("status") == "error":
                    final_text = description # fallback

                # send message
                await self._send_message(f"📸 **Новая сцена из Бангладеш**\n[Фото]({img_url})\n\n{final_text}")

                # Sleep a bit between images
                await self._sleep_cancellable(5)
