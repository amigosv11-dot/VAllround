import asyncio
import logging
import httpx
from src.worker.vision import process_image_from_bytes
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback):
        self._stop_event = asyncio.Event()
        self.send_message_callback = send_message_callback

    def start(self):
        """Starts the daemon. Needs to be awaited/run in loop outside."""
        self._stop_event.clear()

    def stop(self):
        """Stops the daemon."""
        self._stop_event.set()

    async def run(self):
        """Run the continuous parsing loop."""
        offset = 0
        while not self._stop_event.is_set():
            try:
                # 1. Fetch from Wikimedia Commons
                url = "https://commons.wikimedia.org/w/api.php"
                params = {
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": "Bangladesh",
                    "gsrnamespace": "6",
                    "gsrlimit": "1",
                    "gsroffset": offset,
                    "prop": "imageinfo",
                    "iiprop": "url",
                    "format": "json"
                }
                headers = {
                    "User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"
                }

                async with httpx.AsyncClient(timeout=30) as client:
                    resp = await client.get(url, params=params, headers=headers)
                    if resp.status_code != 200:
                        logger.error(f"Wikimedia API HTTP error {resp.status_code}")
                        await asyncio.sleep(60)
                        continue

                    data = resp.json()
                    pages = data.get("query", {}).get("pages", {})
                    if not pages:
                        logger.warning("No more pages found on Wikimedia Commons.")
                        break # or reset offset

                    # Process the first valid image
                    processed = False
                    for page_id, page_info in pages.items():
                        imageinfo = page_info.get("imageinfo", [])
                        if not imageinfo:
                            offset += 1
                            continue

                        img_url = imageinfo[0].get("url")
                        if not img_url:
                            offset += 1
                            continue

                        # Validate extensions
                        ext = img_url.lower().split('.')[-1]
                        if ext not in ["jpg", "jpeg", "png", "webp"]:
                            logger.info(f"Skipping unsupported format: {img_url}")
                            offset += 1
                            continue

                        # Download image
                        img_resp = await client.get(img_url, headers=headers)
                        if img_resp.status_code != 200:
                            logger.error(f"Failed to download image {img_url}")
                            offset += 1
                            continue

                        img_bytes = img_resp.content
                        mime_type = f"image/{'jpeg' if ext == 'jpg' else ext}"

                        # Process with Gemini
                        gemini_prompt = "Опиши это изображение из Бангладеш подробно для постановки сцены, максимально приближенной к реальности."
                        gemini_result = await asyncio.wait_for(
                            process_image_from_bytes(
                                image_bytes=img_bytes,
                                filename=img_url.split('/')[-1],
                                prompt=gemini_prompt,
                                mime_type=mime_type
                            ),
                            timeout=300
                        )

                        if gemini_result["status"] != "ok":
                            logger.error(f"Gemini error: {gemini_result.get('error')}")
                            offset += 1
                            continue

                        # Process with Claude
                        claude_prompt = f"Тебе дано разрешение на запуск скриптов... На основе этого описания сцены: '{gemini_result['text']}', предложи дополнительные детали для реалистичного 3D-окружения."
                        claude_result = await asyncio.wait_for(
                            ask_claude(question=claude_prompt, model="claude-opus"),
                            timeout=300
                        )

                        if claude_result["status"] != "ok":
                            logger.error(f"Claude error: {claude_result.get('error')}")
                            offset += 1
                            continue

                        # Construct output message
                        output_msg = f"🟢 **Новое изображение из Бангладеш**\n\n"
                        output_msg += f"URL: {img_url}\n\n"
                        output_msg += f"**Описание (Gemini)**:\n{gemini_result['text']}\n\n"
                        output_msg += f"**Дополнения (Claude)**:\n{claude_result['text']}"

                        # Send in chunks
                        await self._send_chunked_message(output_msg)

                        processed = True
                        offset += 1
                        break # Wait for sleep, then next image

                # Sleep before fetching next
                await asyncio.sleep(60)

            except asyncio.TimeoutError:
                logger.error("Timeout in API calls. Restarting iteration.")
            except Exception as e:
                logger.error(f"Exception in ParserDaemon run loop: {e}")
                # Potentially exhausted quota or other fatal error, sleep 5 hours
                await asyncio.sleep(5 * 3600)

    async def _send_chunked_message(self, text: str):
        """Sends message in chunks of 4000 characters."""
        chunk_size = 4000
        for i in range(0, len(text), chunk_size):
            chunk = text[i:i+chunk_size]
            try:
                if asyncio.iscoroutinefunction(self.send_message_callback):
                    await self.send_message_callback(chunk)
                else:
                    self.send_message_callback(chunk)
            except Exception as e:
                logger.error(f"Error sending message chunk via callback: {e}")
