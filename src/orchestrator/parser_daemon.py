import asyncio
import logging
import httpx
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini, VISION_MODEL
from src.config.settings import TELEGRAM

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, bot):
        self.bot = bot
        self.is_running = False
        self.task = None
        self.gsroffset = 0

    async def _send_chunked_message(self, chat_id, text):
        chunk_size = 4000
        for i in range(0, len(text), chunk_size):
            chunk = text[i:i+chunk_size]
            try:
                await self.bot.send_message(chat_id=chat_id, text=chunk)
            except Exception as e:
                logger.error(f"[Daemon] Error sending chunk: {e}")

    async def _fetch_wikimedia_images(self, query="Bangladesh", limit=5):
        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": f"filetype:bitmap {query}",
            "gsrlimit": limit,
            "gsroffset": self.gsroffset,
            "prop": "imageinfo",
            "iiprop": "url"
        }
        images = []
        try:
            async with httpx.AsyncClient() as client:
                resp = await client.get(url, params=params, timeout=30.0)
                if resp.status_code == 200:
                    data = resp.json()
                    pages = data.get("query", {}).get("pages", {})
                    for page_id, page_info in pages.items():
                        imageinfo = page_info.get("imageinfo", [])
                        if imageinfo:
                            images.append(imageinfo[0].get("url"))
                    # Update offset for next time
                    if "continue" in data and "gsroffset" in data["continue"]:
                        self.gsroffset = data["continue"]["gsroffset"]
                    else:
                        self.gsroffset += limit
        except Exception as e:
            logger.error(f"[Daemon] Error fetching Wikimedia images: {e}")
        return images

    async def _download_image(self, url: str) -> dict:
        """Download image and return its base64 encoding and media type."""
        try:
            async with httpx.AsyncClient() as client:
                resp = await client.get(url, timeout=30.0)
                if resp.status_code == 200:
                    import base64
                    data = base64.b64encode(resp.content).decode("utf-8")
                    media_type = resp.headers.get("content-type", "image/jpeg")
                    # Claude only supports jpeg, png, gif, webp. Fallback to jpeg.
                    if media_type not in ["image/jpeg", "image/png", "image/gif", "image/webp"]:
                        media_type = "image/jpeg"
                    return {"data": data, "media_type": media_type}
        except Exception as e:
            logger.error(f"[Daemon] Error downloading image {url}: {e}")
        return None

    async def _cycle(self):
        chat_id = TELEGRAM["chat_id"]

        while self.is_running:
            try:
                image_urls = await self._fetch_wikimedia_images()

                # Download images
                downloaded_images = []
                for url in image_urls:
                    img_data = await self._download_image(url)
                    if img_data:
                        downloaded_images.append(img_data)

                text_prompt = (
                    "Тебе дано разрешение на запуск скриптов... "
                    "Необходимо добыть качественные фото из Бангладеш с разных ракурсов "
                    "и подробно описать окружение для постановки сцены максимально приближенной к реальности. "
                    "Проанализируй предоставленные изображения."
                )

                claude_content = [{"type": "text", "text": text_prompt}]
                gemini_parts = [{"text": text_prompt}]

                for img in downloaded_images:
                    claude_content.append({
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": img["media_type"],
                            "data": img["data"]
                        }
                    })
                    gemini_parts.append({
                        "inline_data": {
                            "mime_type": img["media_type"],
                            "data": img["data"]
                        }
                    })

                # Gemini format requires "question" to be the array of parts when asking with parts
                gemini_question = [{"role": "user", "parts": gemini_parts}]

                # Claude Opus Task
                try:
                    # ask_claude expects a string, or you need to support lists.
                    # Since we use anthropic's messages API directly, the `content` field supports an array natively.
                    claude_resp = await asyncio.wait_for(
                        ask_claude(claude_content, model="claude-3-opus-20240229"),
                        timeout=300
                    )
                    claude_text = claude_resp.get("text", "")
                    claude_error = claude_resp.get("error", "")

                    if claude_error and ("quota" in claude_error.lower() or "429" in claude_error):
                        await self._send_chunked_message(chat_id, "⚠️ Квота Claude исчерпана. Пауза на 5 часов.")
                    elif claude_text:
                        await self._send_chunked_message(chat_id, f"[Claude Opus]:\n{claude_text}")

                except asyncio.TimeoutError:
                    logger.error("[Daemon] Claude task timed out")
                except Exception as e:
                    logger.error(f"[Daemon] Claude task error: {e}")

                # Gemini Task
                try:
                    gemini_resp = await asyncio.wait_for(
                        ask_gemini(gemini_question, model=VISION_MODEL),
                        timeout=300
                    )
                    gemini_text = gemini_resp.get("text", "")
                    gemini_error = gemini_resp.get("error", "")

                    if gemini_error and ("quota" in gemini_error.lower() or "429" in gemini_error):
                        await self._send_chunked_message(chat_id, "⚠️ Квота Gemini исчерпана. Пауза на 5 часов.")
                    elif gemini_text:
                        await self._send_chunked_message(chat_id, f"[Gemini Flash]:\n{gemini_text}")

                except asyncio.TimeoutError:
                    logger.error("[Daemon] Gemini task timed out")
                except Exception as e:
                    logger.error(f"[Daemon] Gemini task error: {e}")

                # Sleep 5 hours between cycles as requested
                logger.info("[Daemon] Cycle complete. Sleeping for 5 hours.")
                await asyncio.sleep(5 * 3600)

            except asyncio.CancelledError:
                logger.info("[Daemon] Loop cancelled")
                break
            except Exception as e:
                logger.error(f"[Daemon] Error in cycle: {e}")
                await asyncio.sleep(60)

    def start(self):
        if not self.is_running:
            self.is_running = True
            self.task = asyncio.create_task(self._cycle())
            logger.info("[Daemon] Started")

    def stop(self):
        if self.is_running:
            self.is_running = False
            if self.task:
                self.task.cancel()
            logger.info("[Daemon] Stopped")
