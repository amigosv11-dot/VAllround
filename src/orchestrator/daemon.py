import asyncio
import logging
import httpx
from src.worker.vision import process_image_from_bytes
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback=None):
        self._stop_event = asyncio.Event()
        self._task = None
        self.send_message_callback = send_message_callback
        self.seen_urls = set()

    async def start(self):
        if self._task is None:
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run())

    async def stop(self):
        if self._task:
            self._stop_event.set()
            try:
                # Allow task to process cancellation
                self._task.cancel()
                try:
                    await asyncio.wait_for(self._task, timeout=5.0)
                except asyncio.TimeoutError:
                    pass
            except asyncio.CancelledError:
                pass
            finally:
                self._task = None

    async def _send_msg(self, msg: str):
        if self.send_message_callback:
            try:
                # Telegram has 4096 char limit
                for i in range(0, len(msg), 4000):
                    chunk = msg[i:i+4000]
                    if asyncio.iscoroutinefunction(self.send_message_callback):
                        await self.send_message_callback(chunk)
                    else:
                        self.send_message_callback(chunk)
            except Exception as e:
                logger.error(f"[DAEMON] Failed to send message: {e}")

    async def _run(self):
        try:
            await self._send_msg("🟢 ParserDaemon started")

            while not self._stop_event.is_set():
                try:
                    await self._cycle()
                except Exception as e:
                    # Check for quota exhaustion
                    if "429" in str(e) or "quota" in str(e).lower():
                        await self._send_msg("⚠️ API Quota exhausted. Sleeping for 5 hours.")
                        try:
                            # 5 hours sleep using stop_event wait
                            await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                        except asyncio.TimeoutError:
                            pass
                    else:
                        logger.error(f"[DAEMON] Cycle error: {e}")
                        await asyncio.sleep(60) # Sleep before retrying

                # Check if we should continue
                if self._stop_event.is_set():
                    break

                # Short delay between iterations
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=10.0)
                except asyncio.TimeoutError:
                    pass

        except asyncio.CancelledError:
            pass
        finally:
            await self._send_msg("🔴 ParserDaemon stopped")

    async def _cycle(self):
        """Fetch image, process with Vision, describe with Claude."""
        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": "Bangladesh landscape OR street OR village",
            "gsrnamespace": "6",  # Files only
            "gsrlimit": "10",
            "prop": "imageinfo",
            "iiprop": "url|mime",
            "gsroffset": str(len(self.seen_urls) % 1000) # Pagination
        }
        headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}

        async with httpx.AsyncClient() as client:
            resp = await asyncio.wait_for(client.get(url, params=params, headers=headers), timeout=30.0)
            resp.raise_for_status()
            data = resp.json()

        pages = data.get("query", {}).get("pages", {})
        if not pages:
            logger.info("[DAEMON] No images found in this cycle.")
            return

        for page_id, page_data in pages.items():
            if self._stop_event.is_set():
                break

            image_info = page_data.get("imageinfo", [{}])[0]
            file_url = image_info.get("url")
            mime_type = image_info.get("mime", "")

            if not file_url or file_url in self.seen_urls:
                continue

            valid_exts = (".jpg", ".jpeg", ".png", ".webp")
            if not any(file_url.lower().endswith(ext) for ext in valid_exts):
                 continue

            self.seen_urls.add(file_url)

            # Download image
            async with httpx.AsyncClient() as client:
                img_resp = await asyncio.wait_for(client.get(file_url, headers=headers), timeout=60.0)
                img_resp.raise_for_status()
                image_bytes = img_resp.content

            # Process with Gemini Vision
            await self._send_msg(f"📷 Обрабатываю изображение: {file_url}")
            vision_prompt = "Опиши подробно окружение на этой фотографии: архитектуру, природу, людей, предметы, освещение. Выдели характерные черты Бангладеш."

            vision_res = await asyncio.wait_for(
                process_image_from_bytes(image_bytes, mime_type=mime_type, filename=file_url, prompt=vision_prompt),
                timeout=300.0
            )

            if vision_res.get("status") == "error":
                if "429" in str(vision_res.get("error")) or "quota" in str(vision_res.get("error")).lower():
                    raise Exception(f"Quota error: {vision_res.get('error')}")
                logger.error(f"[DAEMON] Vision error: {vision_res.get('error')}")
                continue

            vision_text = vision_res.get("text", "")

            # Send to Claude for scene generation
            claude_prompt = f"На основе этого описания фотографии из Бангладеш, составь подробное руководство по постановке сцены, максимально приближенной к реальности. Опиши атмосферу, детали окружения, возможный реквизит и особенности освещения.\n\nОписание фото:\n{vision_text}"

            claude_res = await asyncio.wait_for(
                ask_claude(claude_prompt, model="claude-3-opus-20240229"),
                timeout=300.0
            )

            if claude_res.get("status") == "error":
                if "429" in str(claude_res.get("error")) or "quota" in str(claude_res.get("error")).lower():
                    raise Exception(f"Quota error: {claude_res.get('error')}")
                logger.error(f"[DAEMON] Claude error: {claude_res.get('error')}")
                continue

            claude_text = claude_res.get("text", "")

            if not isinstance(claude_text, str):
                claude_text = str(claude_text)

            result_msg = f"📍 **Сцена: Бангладеш**\n[Оригинал]({file_url})\n\n{claude_text}"
            await self._send_msg(result_msg)
