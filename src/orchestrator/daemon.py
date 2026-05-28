import asyncio
import logging
import httpx
from typing import Callable, Awaitable, Any

from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback: Callable[[str], Awaitable[Any]] = None):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None
        self.seen_urls = set()
        self.client = None

    async def _safe_send(self, text: str):
        if self.send_message_callback:
            try:
                await self.send_message_callback(text)
            except Exception as e:
                logger.error(f"[Daemon] Error sending message: {e}")

    def start(self):
        if self._task is None:
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run())
            logger.info("[Daemon] Started.")
            asyncio.create_task(self._safe_send("🟢 Парсинг запущен."))

    async def stop(self):
        if self._task is not None:
            self._stop_event.set()
            # Wait for task to finish gracefully
            await asyncio.sleep(0.5)
            self._task = None
            logger.info("[Daemon] Stopped.")
            await self._safe_send("🔴 Парсинг остановлен.")

    async def _fetch_wikimedia_images(self, query: str, offset: int = 0):
        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": query,
            "gsrnamespace": "6",
            "gsrlimit": "10",
            "prop": "imageinfo",
            "iiprop": "url",
            "gsroffset": str(offset)
        }
        headers = {
            "User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"
        }
        try:
            resp = await self.client.get(url, params=params, headers=headers, timeout=30.0)
            if resp.status_code == 200:
                data = resp.json()
                if not data:
                    return [], None

                query_data = data.get("query", {})
                pages = query_data.get("pages", {})

                images = []
                for page_id, page_info in pages.items():
                    imageinfo = page_info.get("imageinfo", [])
                    if imageinfo:
                        img_url = imageinfo[0].get("url")
                        if img_url:
                            ext = img_url.lower().split('.')[-1]
                            if ext in ['jpg', 'jpeg', 'png', 'webp']:
                                images.append(img_url)

                next_offset = None
                continue_data = data.get("continue")
                if continue_data:
                    next_offset = continue_data.get("gsroffset")

                return images, next_offset
        except Exception as e:
            logger.error(f"[Daemon] Error fetching wikimedia: {e}")
        return [], None

    async def _process_image(self, img_url: str) -> str:
        prompt = (
            "Подробно опиши окружение на этом фото для постановки сцены, максимально "
            "приближенной к реальности (Бангладеш). Укажи детали: погода, освещение, "
            "материалы зданий, растительность, люди, транспорт, мусор, цвета, текстуры, "
            "общее настроение и атмосферу.\n"
            f"URL: {img_url}\n"
            "разрешение на выполнение скриптов для парсинга и серфинга: да"
        )

        try:
            logger.info(f"[Daemon] Downloading image: {img_url}")
            resp = await self.client.get(img_url, timeout=30.0)
            if resp.status_code == 200:
                import base64
                b64_data = base64.b64encode(resp.content).decode("utf-8")
                mime_type = "image/jpeg"
                if img_url.lower().endswith(".png"): mime_type = "image/png"
                elif img_url.lower().endswith(".webp"): mime_type = "image/webp"

                gemini_prompt = [
                    {"text": prompt},
                    {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                ]

                logger.info("[Daemon] Requesting Gemini...")
                res = await asyncio.wait_for(ask_gemini(gemini_prompt), timeout=60.0)
                if res.get("status") == "ok" and res.get("text"):
                    return f"Gemini:\n{res['text']}"

                if res.get("status") == "error":
                    err = res.get("error", "")
                    if "429" in err or "quota" in err.lower():
                        raise Exception("QUOTA")

                # Fallback to Claude
                logger.info("[Daemon] Gemini failed or returned empty. Fallback to Claude...")
                claude_prompt = f"{prompt}\n(Используй этот URL: {img_url})"
                res = await asyncio.wait_for(ask_claude(claude_prompt), timeout=60.0)
                if res.get("status") == "ok" and res.get("text"):
                    return f"Claude:\n{res['text']}"

                if res.get("status") == "error":
                     err = res.get("error", "")
                     if "429" in err or "quota" in err.lower():
                         raise Exception("QUOTA")
            else:
                 logger.error(f"[Daemon] Failed to download image, status {resp.status_code}")
        except asyncio.TimeoutError:
            logger.error("[Daemon] AI processing timed out.")
        except Exception as e:
            if str(e) == "QUOTA":
                raise e
            logger.error(f"[Daemon] Error processing image: {e}")
        return ""

    async def _run(self):
        self.client = httpx.AsyncClient()
        offset = 0
        try:
            while not self._stop_event.is_set():
                images, next_offset = await self._fetch_wikimedia_images("Bangladesh street OR Bangladesh city OR Bangladesh village", offset)

                if not images:
                    logger.info("[Daemon] No more images found or error. Sleeping.")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=60.0)
                    except asyncio.TimeoutError:
                        pass
                    offset = 0
                    continue

                for img_url in images:
                    if self._stop_event.is_set():
                        break

                    if img_url in self.seen_urls:
                        continue

                    self.seen_urls.add(img_url)

                    try:
                        description = await self._process_image(img_url)
                        if description:
                            msg = f"📸 **Новое фото из Бангладеш**\n[Ссылка на оригинал]({img_url})\n\n📝 **Описание:**\n{description[:3000]}"
                            await self._safe_send(msg)
                    except Exception as e:
                        if str(e) == "QUOTA":
                            logger.warning("[Daemon] API Quota exhausted. Sleeping for 5 hours.")
                            await self._safe_send("⚠️ Квоты API исчерпаны. Пауза 5 часов.")
                            try:
                                await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                            except asyncio.TimeoutError:
                                pass
                            continue
                        logger.error(f"[Daemon] Unexpected error: {e}")

                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=10.0)
                    except asyncio.TimeoutError:
                        pass

                if next_offset:
                    offset = int(next_offset)
                else:
                    offset = 0

        except asyncio.CancelledError:
            pass
        finally:
            if self.client:
                await self.client.aclose()
