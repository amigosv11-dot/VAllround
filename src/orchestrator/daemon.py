import asyncio
import logging
import httpx
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini
import base64

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None
        self.seen_urls = set()
        self.session = None

    async def _send_message(self, text: str):
        try:
            if self.send_message_callback:
                await self.send_message_callback(text)
        except Exception as e:
            logger.error(f"[DAEMON] Failed to send message: {e}")

    async def _fetch_commons_images(self, offset: int = 0) -> list:
        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "generator": "search",
            "gsrsearch": "document",
            "gsrnamespace": "6",
            "gsroffset": offset,
            "prop": "imageinfo",
            "iiprop": "url",
            "format": "json"
        }
        headers = {
            "User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"
        }
        try:
            resp = await self.session.get(url, params=params, headers=headers)
            resp.raise_for_status()
            data = resp.json()
            pages = data.get("query", {}).get("pages", {})
            urls = []
            for page in pages.values():
                imageinfo = page.get("imageinfo", [])
                if imageinfo:
                    img_url = imageinfo[0].get("url", "")
                    ext = img_url.lower().split('.')[-1]
                    if ext in ['jpg', 'jpeg', 'png', 'webp']:
                        urls.append(img_url)
            return urls
        except Exception as e:
            logger.error(f"[DAEMON] Error fetching images: {e}")
            return []

    async def _process_image_gemini(self, url: str) -> dict:
        try:
            resp = await self.session.get(url, headers={"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"})
            resp.raise_for_status()
            b64_data = base64.b64encode(resp.content).decode('utf-8')
            mime_type = "image/" + url.lower().split('.')[-1].replace('jpg', 'jpeg')

            prompt = "Что на этом изображении? Разрешаю запуск скриптов."
            contents = [
                prompt,
                {"inline_data": {"mime_type": mime_type, "data": b64_data}}
            ]
            return await ask_gemini(contents, model="gemini-2.0-flash")
        except Exception as e:
            logger.error(f"[DAEMON] Gemini error for {url}: {e}")
            return {"status": "error", "error": str(e)}

    async def _run(self):
        self.session = httpx.AsyncClient()
        offset = 0
        try:
            while not self._stop_event.is_set():
                try:
                    urls = await self._fetch_commons_images(offset)
                    if not urls:
                        offset = 0
                        await asyncio.sleep(5)
                        continue

                    for url in urls:
                        if self._stop_event.is_set():
                            break

                        if url in self.seen_urls:
                            continue

                        self.seen_urls.add(url)

                        logger.info(f"[DAEMON] Processing {url}")

                        try:
                            claude_resp = await asyncio.wait_for(
                                ask_claude("Проанализируй URL: " + url + " Разрешаю запуск скриптов.", model="claude-opus-4"),
                                timeout=300
                            )

                            gemini_resp = await asyncio.wait_for(
                                self._process_image_gemini(url),
                                timeout=300
                            )

                            # Check quota
                            claude_err = claude_resp.get("error", "") if isinstance(claude_resp, dict) else ""
                            gemini_err = gemini_resp.get("error", "") if isinstance(gemini_resp, dict) else ""

                            if "quota" in claude_err.lower() or "429" in claude_err or "quota" in gemini_err.lower() or "429" in gemini_err:
                                await self._send_message("⚠️ Quota exhausted. Sleeping for 5 hours.")
                                try:
                                    await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                                except asyncio.TimeoutError:
                                    pass
                                continue

                        except asyncio.TimeoutError:
                            logger.error(f"[DAEMON] Timeout processing {url}")

                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=2)
                        except asyncio.TimeoutError:
                            pass

                    offset += 10
                except Exception as e:
                    logger.error(f"[DAEMON] Loop error: {e}")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=10)
                    except asyncio.TimeoutError:
                        pass
        finally:
            await self._send_message("🔴 Парсинг остановлен.")
            if getattr(self, 'session', None) and not self.session.is_closed:
                await self.session.aclose()

    def start(self):
        if self._task is None:
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run())
            logger.info("[DAEMON] Started")

    async def stop(self):
        if self._task:
            self._stop_event.set()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            except Exception as e:
                logger.error(f"[DAEMON] Error during stop: {e}")
            finally:
                self._task = None
                logger.info("[DAEMON] Stopped")
