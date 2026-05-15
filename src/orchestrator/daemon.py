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

    async def _send_msg(self, text: str):
        if self.send_message_callback:
            try:
                await self.send_message_callback(text)
            except Exception as e:
                logger.error(f"[DAEMON] Failed to send message: {e}")

    def start(self):
        if self._task is None:
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run())
            logger.info("[DAEMON] Started.")
            return True
        return False

    def stop(self):
        if self._task is not None:
            self._stop_event.set()
            self._task.cancel()
            self._task = None
            logger.info("[DAEMON] Stopped.")
            return True
        return False

    async def _run(self):
        await self._send_msg("🟢 ParserDaemon started. Looking for images of Bangladesh...")
        try:
            client = httpx.AsyncClient(timeout=30.0)
            offset = 0

            while not self._stop_event.is_set():
                url = "https://commons.wikimedia.org/w/api.php"
                params = {
                    "action": "query",
                    "generator": "search",
                    "gsrnamespace": "6",
                    "gsrsearch": "Bangladesh",
                    "gsrlimit": "10",
                    "gsroffset": str(offset),
                    "prop": "imageinfo",
                    "iiprop": "url",
                    "format": "json"
                }
                headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}

                try:
                    resp = await client.get(url, params=params, headers=headers)
                    if resp.status_code != 200:
                        logger.error(f"Wikimedia API returned HTTP {resp.status_code}")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=60)
                        except asyncio.TimeoutError:
                            pass
                        continue

                    data = resp.json()
                    pages = data.get("query", {}).get("pages", {})

                    if not pages:
                        offset = 0 # loop back if no more
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=60)
                        except asyncio.TimeoutError:
                            pass
                        continue

                    for page_id, page_data in pages.items():
                        if self._stop_event.is_set():
                            break

                        image_info = page_data.get("imageinfo", [])
                        if not image_info:
                            continue

                        image_url = image_info[0].get("url")
                        if not image_url or image_url in self.seen_urls:
                            continue

                        ext = image_url.split('.')[-1].lower()
                        if ext not in ['jpg', 'jpeg', 'png', 'webp']:
                            self.seen_urls.add(image_url)
                            continue

                        self.seen_urls.add(image_url)

                        logger.info(f"[DAEMON] Downloading {image_url}")
                        try:
                            img_resp = await client.get(image_url, headers=headers)
                            if img_resp.status_code != 200:
                                continue

                            img_bytes = img_resp.content
                            mime_type = f"image/{ext if ext != 'jpg' else 'jpeg'}"

                            logger.info(f"[DAEMON] Asking Gemini Vision...")
                            vision_prompt = "Опиши это фото из Бангладеш подробно: освещение, объекты, люди, атмосфера, цвета, композиция, ракурс."
                            vision_res = await asyncio.wait_for(
                                process_image_from_bytes(img_bytes, mime_type, vision_prompt),
                                timeout=300
                            )

                            # Check quota
                            if vision_res.get("status") == "error":
                                err = str(vision_res.get("error", "")).lower()
                                if "429" in err or "quota" in err:
                                    logger.warning("[DAEMON] Vision API quota exceeded. Sleeping for 5 hours.")
                                    await self._send_msg("⚠️ Квота Vision API исчерпана. Сплю 5 часов.")
                                    try:
                                        await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                                    except asyncio.TimeoutError:
                                        pass
                                    continue
                                else:
                                    logger.error(f"[DAEMON] Vision error: {err}")
                                    continue

                            vision_text = vision_res.get("text", "")
                            if not vision_text:
                                continue

                            logger.info(f"[DAEMON] Asking Claude to refine...")
                            claude_prompt = f"Перепиши это описание фото из Бангладеш, сделав его максимально полезным для постановки реалистичной сцены, как для режиссера. Вот сырое описание: {vision_text}"
                            claude_res = await asyncio.wait_for(
                                ask_claude(claude_prompt, model="claude-3-opus-20240229"),
                                timeout=300
                            )

                            if claude_res.get("status") == "error":
                                err = str(claude_res.get("error", "")).lower()
                                if "429" in err or "quota" in err:
                                    logger.warning("[DAEMON] Claude API quota exceeded. Sleeping for 5 hours.")
                                    await self._send_msg("⚠️ Квота Claude API исчерпана. Сплю 5 часов.")
                                    try:
                                        await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                                    except asyncio.TimeoutError:
                                        pass
                                    continue
                                else:
                                    logger.error(f"[DAEMON] Claude error: {err}")
                                    continue

                            claude_text = claude_res.get("text", "")
                            if claude_text:
                                await self._send_msg(f"📷 **Новое фото из Бангладеш**\n[Ссылка]({image_url})\n\n{claude_text[:1000]}...")

                        except Exception as e:
                            logger.error(f"[DAEMON] Error processing {image_url}: {e}")

                        # sleep a bit between processing images
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=10)
                        except asyncio.TimeoutError:
                            pass

                    offset += 10 # Next page

                except Exception as e:
                    logger.error(f"[DAEMON] Loop error: {e}")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=60)
                    except asyncio.TimeoutError:
                        pass

            await client.aclose()
        finally:
            await self._send_msg("🔴 ParserDaemon stopped.")
