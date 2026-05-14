import asyncio
import logging
import httpx
from typing import Optional, Callable
from src.worker.vision import process_image_from_bytes
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback: Optional[Callable] = None):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None
        self.seen_urls = set()
        self.client = None

    async def _send_msg(self, text: str):
        if self.send_message_callback:
            try:
                await self.send_message_callback(text)
            except Exception as e:
                logger.error(f"[DAEMON] Failed to send message: {e}")

    async def _fetch_images(self, offset: str = ""):
        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "generator": "search",
            "gsrsearch": "Bangladesh",
            "gsrnamespace": "6",
            "gsrlimit": "10",
            "prop": "imageinfo",
            "iiprop": "url",
            "format": "json",
            "utf8": "1"
        }
        if offset:
            params["gsroffset"] = offset

        headers = {
            "User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"
        }

        try:
            resp = await self.client.get(url, params=params, headers=headers)
            resp.raise_for_status()
            data = resp.json()
            return data
        except Exception as e:
            logger.error(f"[DAEMON] Failed to fetch images from Wikimedia: {e}")
            return None

    async def _process_image(self, title: str, image_url: str):
        logger.info(f"[DAEMON] Processing image: {title}")

        # Download image
        try:
            headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}
            resp = await self.client.get(image_url, headers=headers)
            resp.raise_for_status()
            image_bytes = resp.content
        except Exception as e:
            logger.error(f"[DAEMON] Failed to download image {image_url}: {e}")
            return False

        # Get vision description
        prompt = "Опиши подробно, что изображено на картинке. Сосредоточься на деталях окружения, объектах, освещении, атмосфере, людях и их занятиях."
        vision_result = await process_image_from_bytes(image_bytes, filename=title, prompt=prompt)

        if vision_result["status"] != "ok":
            error_msg = vision_result.get("error", "Unknown error")
            logger.error(f"[DAEMON] Vision error: {error_msg}")

            if "quota" in error_msg.lower() or "429" in error_msg:
                return "quota"
            return False

        vision_text = vision_result["text"]

        # Formulate scene description using Claude
        claude_prompt = f"""
На основе следующего описания фотографии из Бангладеш, составь максимально подробное и реалистичное описание окружения для постановки сцены:

Описание:
{vision_text}

Требования:
- Опиши атмосферу, цвета, текстуры, запахи, звуки (предполагаемые).
- Выдели ключевые элементы для воссоздания реалистичной сцены.
- Пиши живо и увлекательно.
"""
        claude_result = await ask_claude(claude_prompt, model="claude-3-opus-20240229")

        if claude_result["status"] != "ok":
            error_msg = claude_result.get("error", "Unknown error")
            logger.error(f"[DAEMON] Claude error: {error_msg}")

            if "quota" in error_msg.lower() or "429" in error_msg:
                return "quota"
            return False

        final_description = claude_result["text"]

        message = f"📸 **Новая сцена из Бангладеш!**\n\n**Оригинал:** {image_url}\n\n**Описание сцены:**\n{final_description[:3000]}"
        await self._send_msg(message)

        return True

    async def _loop(self):
        try:
            offset = ""
            while not self._stop_event.is_set():
                if self.client is None or self.client.is_closed:
                    self.client = httpx.AsyncClient(timeout=30.0)

                data = await self._fetch_images(offset)

                if not data or "query" not in data or "pages" not in data["query"]:
                    logger.info("[DAEMON] No more images or error fetching. Sleeping.")
                    await self._send_msg("⚠️ Проблема с получением изображений или они закончились. Жду 1 час.")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=3600)
                    except asyncio.TimeoutError:
                        pass
                    continue

                pages = data["query"]["pages"]
                continue_fetching = True

                for page_id, page_info in pages.items():
                    if self._stop_event.is_set():
                        continue_fetching = False
                        break

                    title = page_info.get("title", "Unknown")

                    if "imageinfo" not in page_info:
                        continue

                    image_url = page_info["imageinfo"][0].get("url")

                    if not image_url:
                        continue

                    # Filter extensions
                    lower_url = image_url.lower()
                    if not any(lower_url.endswith(ext) for ext in [".jpg", ".jpeg", ".png", ".webp"]):
                        continue

                    if image_url in self.seen_urls:
                        continue

                    self.seen_urls.add(image_url)

                    try:
                        res = await asyncio.wait_for(self._process_image(title, image_url), timeout=300)
                    except asyncio.TimeoutError:
                        logger.error(f"[DAEMON] Processing {image_url} timed out.")
                        res = False

                    if res == "quota":
                        await self._send_msg("🔴 Исчерпаны квоты API. Засыпаю на 5 часов.")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                        except asyncio.TimeoutError:
                            pass
                        # Recreate client after long sleep
                        if self.client and not self.client.is_closed:
                            await self.client.aclose()
                        self.client = httpx.AsyncClient(timeout=30.0)
                        continue_fetching = False
                        break

                    # Sleep between processing to avoid rate limiting on our end
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=10)
                    except asyncio.TimeoutError:
                        pass

                if continue_fetching and "continue" in data and "gsroffset" in data["continue"]:
                    offset = str(data["continue"]["gsroffset"])
                elif continue_fetching:
                    # Reset offset if we reached the end but want to keep running
                    offset = ""
                    await self._send_msg("✅ Пройдена вся доступная выдача. Жду 1 час перед повтором.")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=3600)
                    except asyncio.TimeoutError:
                        pass
        except asyncio.CancelledError:
            logger.info("[DAEMON] Task cancelled.")
        except Exception as e:
            logger.error(f"[DAEMON] Critical error in loop: {e}")
            await self._send_msg(f"❌ Критическая ошибка в демоне: {e}")
        finally:
            if self.client and not self.client.is_closed:
                await self.client.aclose()
            logger.info("[DAEMON] Loop stopped.")

    def start(self):
        if self._task is None:
            logger.info("[DAEMON] Starting daemon...")
            self._stop_event.clear()
            self._task = asyncio.create_task(self._loop())
            return True
        return False

    async def stop(self):
        if self._task is not None:
            logger.info("[DAEMON] Stopping daemon...")
            self._stop_event.set()

            # Need to yield control to event loop for task cancel to take effect
            await asyncio.sleep(0)

            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

            if self.client and not self.client.is_closed:
                await self.client.aclose()
            return True
        return False
