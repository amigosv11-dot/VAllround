import asyncio
import logging
import httpx
from typing import Callable, Awaitable, Optional

from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback: Callable[[str], Awaitable[None]] = None):
        self._stop_event = asyncio.Event()
        self._task: Optional[asyncio.Task] = None
        self.send_message_callback = send_message_callback
        self.seen_urls = set()
        self.client = None

    async def _send_msg(self, msg: str):
        if self.send_message_callback:
            try:
                await self.send_message_callback(msg)
            except Exception as e:
                logger.error(f"[DAEMON] Failed to send message: {e}")

    def start(self):
        if self._task is None:
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_loop())
            logger.info("[DAEMON] Started.")

    def stop(self):
        self._stop_event.set()
        if self._task:
            logger.info("[DAEMON] Stopping...")

    async def wait_until_stopped(self):
        if self._task:
            await self._task

    async def _fetch_wikimedia_images(self, offset: int) -> list:
        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "generator": "search",
            "gsrsearch": "filetype:bitmap",
            "gsrnamespace": "6",
            "gsrlimit": "10",
            "gsroffset": str(offset),
            "prop": "imageinfo",
            "iiprop": "url|ext",
            "format": "json"
        }
        headers = {
            "User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"
        }
        try:
            resp = await self.client.get(url, params=params, headers=headers)
            resp.raise_for_status()
            data = resp.json()
            pages = data.get("query", {}).get("pages", {})
            results = []
            for page_id, page_data in pages.items():
                imageinfo = page_data.get("imageinfo", [])
                if imageinfo:
                    url = imageinfo[0].get("url")
                    ext = imageinfo[0].get("ext", "").lower()
                    if url and ext in ["jpg", "jpeg", "png", "webp"]:
                        results.append(url)
            return results
        except Exception as e:
            logger.error(f"[DAEMON] Failed to fetch images: {e}")
            return []

    async def _run_loop(self):
        try:
            await self._send_msg("🟢 Демон парсинга запущен.")
            self.client = httpx.AsyncClient()
            offset = 0

            while not self._stop_event.is_set():
                images = await self._fetch_wikimedia_images(offset)
                offset += 10

                if not images:
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=10)
                    except asyncio.TimeoutError:
                        pass
                    continue

                for img_url in images:
                    if self._stop_event.is_set():
                        break

                    if img_url in self.seen_urls:
                        continue

                    self.seen_urls.add(img_url)

                    try:
                        # Opus prompt
                        opus_prompt = f"Опиши, что ты думаешь об этом изображении (по URL, если можешь): {img_url}"
                        opus_resp = await asyncio.wait_for(
                            ask_claude(question=opus_prompt, model="claude-3-opus-20240229"),
                            timeout=300
                        )

                        # Gemini prompt
                        gemini_prompt = "Опиши это изображение: " + img_url
                        gemini_resp = await asyncio.wait_for(
                            ask_gemini(question=gemini_prompt, model="gemini-2.0-flash"),
                            timeout=300
                        )

                        # Check quotas
                        def is_quota_error(resp):
                            if isinstance(resp, dict):
                                err = resp.get("error", "").lower()
                                return "429" in err or "quota" in err
                            elif isinstance(resp, str):
                                return "429" in resp.lower() or "quota" in resp.lower()
                            return False

                        if is_quota_error(opus_resp) or is_quota_error(gemini_resp):
                            logger.warning("[DAEMON] Quota exhausted. Sleeping for 5 hours.")
                            await self._send_msg("⏳ Квоты исчерпаны. Ухожу в сон на 5 часов...")
                            try:
                                await asyncio.wait_for(self._stop_event.wait(), timeout=18000)
                            except asyncio.TimeoutError:
                                pass
                            if not self._stop_event.is_set():
                                await self._send_msg("🔄 Пробуждение после сна, продолжаю работу.")
                            break # break the inner for loop to fetch new images or exit

                    except asyncio.TimeoutError:
                        logger.warning(f"[DAEMON] Timeout processing {img_url}")
                    except Exception as e:
                        logger.error(f"[DAEMON] Error processing {img_url}: {e}")

                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=5)
                except asyncio.TimeoutError:
                    pass

        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error(f"[DAEMON] Fatal error in loop: {e}")
        finally:
            if self.client and not self.client.is_closed:
                await self.client.aclose()
            self._task = None
            await self._send_msg("🔴 Демон парсинга остановлен.")
            logger.info("[DAEMON] Stopped.")
