import asyncio
import logging
import httpx
from typing import Callable
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude
from src.config.settings import TELEGRAM

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback: Callable = None):
        self._stop_event = asyncio.Event()
        self._task = None
        self.send_message_callback = send_message_callback
        self.client = None
        self.seen_urls = set()

    async def _send_msg(self, text: str):
        if self.send_message_callback:
            chat_id = TELEGRAM.get("chat_id")
            if chat_id:
                try:
                    await self.send_message_callback(chat_id=chat_id, text=text)
                except Exception as e:
                    logger.error(f"Failed to send message: {e}")

    def start(self):
        if self._task is None:
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_loop())
            logger.info("ParserDaemon started")
            asyncio.create_task(self._send_msg("🟢 Парсинг запущен."))

    async def stop(self):
        if self._task is not None:
            self._stop_event.set()
            # Do not cancel the task, let it exit gracefully
            await self._task
            self._task = None
            logger.info("ParserDaemon stopped")
            await self._send_msg("🔴 Парсинг остановлен.")

    async def _fetch_images(self, offset: int = 0) -> list:
        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "generator": "search",
            "gsrsearch": "filetype:bitmap",
            "gsrnamespace": "6",
            "gsrlimit": "10",
            "gsroffset": str(offset),
            "prop": "imageinfo",
            "iiprop": "url",
            "format": "json"
        }
        headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}

        try:
            resp = await self.client.get(url, params=params, headers=headers)
            resp.raise_for_status()
            data = resp.json()

            pages = data.get("query", {}).get("pages", {})
            urls = []
            for page_id, page_data in pages.items():
                imageinfo = page_data.get("imageinfo", [])
                if imageinfo:
                    img_url = imageinfo[0].get("url")
                    if img_url and any(img_url.lower().endswith(ext) for ext in [".jpg", ".jpeg", ".png", ".webp"]):
                        urls.append(img_url)
            return urls
        except Exception as e:
            logger.error(f"Error fetching images: {e}")
            return []

    async def _run_loop(self):
        try:
            if getattr(self, 'client', None) is None or self.client.is_closed:
                self.client = httpx.AsyncClient(timeout=30.0)

            offset = 0

            while not self._stop_event.is_set():
                images = await self._fetch_images(offset)
                if not images:
                    await asyncio.sleep(60)
                    continue

                offset += 10

                for img_url in images:
                    if self._stop_event.is_set():
                        break

                    if img_url in self.seen_urls:
                        await asyncio.sleep(0.1)
                        continue

                    self.seen_urls.add(img_url)

                    prompt = f"Проанализируй изображение по ссылке {img_url}. разрешаю запуск скриптов"

                    try:
                        # Test Gemini
                        gemini_task = ask_gemini(prompt, model="gemini-2.0-flash")
                        gemini_res = await asyncio.wait_for(gemini_task, timeout=300)

                        if isinstance(gemini_res, str):
                            gemini_text = gemini_res
                            gemini_status = "error" if "quota" in gemini_text.lower() else "ok"
                            gemini_error = gemini_text
                        else:
                            gemini_text = gemini_res.get("text", "")
                            gemini_status = gemini_res.get("status", "ok")
                            gemini_error = str(gemini_res.get("error", ""))

                        if gemini_status == "error" and ("quota" in gemini_error.lower() or "429" in gemini_error):
                            await self._send_msg("⏳ Квота Gemini исчерпана. Спим 5 часов...")
                            await self._sleep_interruptible(5 * 3600)
                            continue

                        # Test Claude
                        claude_task = ask_claude(prompt, model="claude-3-opus-20240229")
                        claude_res = await asyncio.wait_for(claude_task, timeout=300)

                        if isinstance(claude_res, str):
                            claude_text = claude_res
                            claude_status = "error" if "quota" in claude_text.lower() else "ok"
                            claude_error = claude_text
                        else:
                            claude_text = claude_res.get("text", "")
                            claude_status = claude_res.get("status", "ok")
                            claude_error = str(claude_res.get("error", ""))

                        if claude_status == "error" and ("quota" in claude_error.lower() or "429" in claude_error):
                            await self._send_msg("⏳ Квота Claude исчерпана. Спим 5 часов...")
                            await self._sleep_interruptible(5 * 3600)
                            continue

                    except asyncio.TimeoutError:
                        logger.warning("Model query timed out, skipping")
                    except Exception as e:
                        logger.error(f"Error querying models: {e}")

                    await asyncio.sleep(5)

        finally:
            if self.client and not self.client.is_closed:
                await self.client.aclose()

    async def _sleep_interruptible(self, duration: float):
        """Sleep that can be interrupted by stop event"""
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=duration)
        except asyncio.TimeoutError:
            pass
