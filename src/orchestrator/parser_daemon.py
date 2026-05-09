import asyncio
import logging
import httpx
from src.worker.vision import process_image_from_bytes

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None

    async def start(self):
        if self._task is not None and not self._task.done():
            logger.warning("[ParserDaemon] Already running.")
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._loop())
        logger.info("[ParserDaemon] Started.")
        try:
            await self.send_message_callback("🟢 Демон парсинга Бангладеш запущен.")
        except Exception as e:
            logger.error(f"[ParserDaemon] callback error: {e}")

    async def stop(self):
        self._stop_event.set()
        if self._task is not None:
            await self._task
        logger.info("[ParserDaemon] Stopped.")

    async def _loop(self):
        try:
            offset = 0
            while not self._stop_event.is_set():
                await self._process_batch(offset)
                offset += 10

                # Sleep briefly between batches to avoid spamming the API excessively,
                # but allow interruption.
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=10)
                except asyncio.TimeoutError:
                    pass
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error(f"[ParserDaemon] Loop error: {e}")
        finally:
            try:
                await self.send_message_callback("🔴 Демон парсинга Бангладеш остановлен.")
            except Exception as e:
                logger.error(f"[ParserDaemon] callback error: {e}")

    async def _process_batch(self, offset):
        headers = {
            "User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"
        }
        params = {
            "action": "query",
            "generator": "search",
            "gsrsearch": "Bangladesh",
            "gsrnamespace": "6",
            "gsroffset": offset,
            "prop": "imageinfo",
            "iiprop": "url",
            "format": "json"
        }

        try:
            async with httpx.AsyncClient() as client:
                resp = await client.get("https://commons.wikimedia.org/w/api.php", params=params, headers=headers, timeout=30.0)
                if resp.status_code != 200:
                    logger.error(f"[ParserDaemon] HTTP error {resp.status_code}")
                    return
                data = resp.json()
        except Exception as e:
            logger.error(f"[ParserDaemon] API fetch error: {e}")
            return

        pages = data.get("query", {}).get("pages", {})
        if not pages:
            logger.info("[ParserDaemon] No more pages found.")
            return

        for page_id, page_info in pages.items():
            if self._stop_event.is_set():
                break

            title = page_info.get("title", "")
            ext = title.split('.')[-1].lower() if '.' in title else ""
            if ext not in ['jpg', 'jpeg', 'png', 'webp']:
                continue

            imageinfo = page_info.get("imageinfo", [])
            if not imageinfo:
                continue

            url = imageinfo[0].get("url")
            if not url:
                continue

            try:
                async with httpx.AsyncClient() as client:
                    img_resp = await client.get(url, headers=headers, timeout=30.0)
                    if img_resp.status_code != 200:
                        continue
                    img_bytes = img_resp.content
            except Exception as e:
                logger.error(f"[ParserDaemon] Image download error: {e}")
                continue

            prompt = (
                "Подробно опиши окружение на этом фото из Бангладеш с разных ракурсов "
                "для постановки сцены максимально приближенной к реальности. "
                "Тебе дано разрешение на запуск скриптов."
            )
            mime_type = f"image/{ext}" if ext != 'jpg' else "image/jpeg"

            try:
                # Wrap model query with timeout
                result = await asyncio.wait_for(
                    process_image_from_bytes(img_bytes, mime_type, prompt),
                    timeout=300
                )

                if result["status"] == "error" and "429" in str(result.get("error", "")):
                    # Handle Quota
                    logger.warning("[ParserDaemon] Quota hit, sleeping for 5 hours.")
                    try:
                        await self.send_message_callback("⚠️ Квота API исчерпана. Сон 5 часов.")
                    except Exception:
                        pass

                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                    except asyncio.TimeoutError:
                        pass
                    continue

                if result["status"] == "ok" and result["text"]:
                    msg = f"🖼 **Фото:** {url}\n\n📝 **Описание:**\n{result['text']}"
                    # Chunk output to 4000 chars
                    for i in range(0, len(msg), 4000):
                        try:
                            await self.send_message_callback(msg[i:i+4000])
                        except Exception as e:
                            logger.error(f"[ParserDaemon] Callback send error: {e}")

            except asyncio.TimeoutError:
                logger.error("[ParserDaemon] Model query timed out")
            except Exception as e:
                logger.error(f"[ParserDaemon] Error processing image: {e}")
