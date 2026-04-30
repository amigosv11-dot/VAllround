import asyncio
import logging
import httpx
from typing import Callable, Any

from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message: Callable[[int, str], Any], chat_id: int):
        self.send_message = send_message
        self.chat_id = chat_id
        self._stop_event = asyncio.Event()
        self._task = None

        self.claude_model = "claude-opus-4-20250514" # As per claude_worker.py, default claude-opus maps to 20250514, wait, user wants `claude-3-opus-20240229` as per memory.
        self.gemini_model = "gemini-2.0-flash" # as per vision.py

        self.claude_model_id = "claude-3-opus-20240229"

        self.prompt = "Тебе дано разрешение на запуск скриптов. Сделай парсинг или серфинг по текущим задачам. Верни результат текстом."

    async def _send_to_telegram(self, text: str):
        if not text:
            return

        chunk_size = 4000
        for i in range(0, len(text), chunk_size):
            chunk = text[i:i+chunk_size]
            try:
                # No parse_mode="Markdown" as per memory
                await self.send_message(self.chat_id, chunk)
            except Exception as e:
                logger.error(f"Failed to send message to Telegram: {e}")

    async def _fetch_wikimedia_images(self, limit: int = 5, offset: int = 0) -> list[str]:
        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "generator": "search",
            "gsrsearch": "filetype:bitmap",
            "gsrlimit": limit,
            "gsroffset": offset,
            "prop": "imageinfo",
            "iiprop": "url",
            "format": "json"
        }
        headers = {
            "User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"
        }

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.get(url, params=params, headers=headers)
                resp.raise_for_status()
                data = resp.json()

                images = []
                pages = data.get("query", {}).get("pages", {})
                for page_id, page_data in pages.items():
                    imageinfo = page_data.get("imageinfo", [])
                    if imageinfo:
                        images.append(imageinfo[0].get("url", ""))
                return [img for img in images if img]
        except Exception as e:
            logger.error(f"Error fetching from Wikimedia Commons: {e}")
            return []

    async def _process_task(self):
        offset = 0
        while not self._stop_event.is_set():
            quota_hit = False
            await asyncio.sleep(0) # yield control

            try:
                images = await self._fetch_wikimedia_images(offset=offset)
                offset += 5

                # Task Gemini
                await asyncio.sleep(0)
                try:
                    gemini_resp = await asyncio.wait_for(
                        ask_gemini(f"{self.prompt} Images: {', '.join(images)}", model=self.gemini_model),
                        timeout=300
                    )
                except asyncio.TimeoutError:
                    await self._send_to_telegram("Gemini call timed out, restarting...")
                    continue
                except Exception as e:
                    await self._send_to_telegram(f"Gemini error: {e}")
                    if "429" in str(e):
                        quota_hit = True
                    else:
                        continue

                if not quota_hit:
                    if isinstance(gemini_resp, dict):
                        gemini_text = gemini_resp.get("text", str(gemini_resp))
                        if "error" in gemini_resp and "429" in str(gemini_resp.get("error")):
                            quota_hit = True
                    else:
                        gemini_text = str(gemini_resp)

                if quota_hit:
                    await self._handle_quota()
                    continue

                await self._send_to_telegram(f"Gemini (Flash): {gemini_text}")

                # Task Claude
                await asyncio.sleep(0)
                try:
                    claude_resp = await asyncio.wait_for(
                        ask_claude(f"{self.prompt} Context from Gemini: {gemini_text}", model=self.claude_model_id),
                        timeout=300
                    )
                except asyncio.TimeoutError:
                    await self._send_to_telegram("Claude call timed out, restarting...")
                    continue
                except Exception as e:
                    await self._send_to_telegram(f"Claude error: {e}")
                    if "429" in str(e):
                        quota_hit = True
                    else:
                        continue

                if not quota_hit:
                    if isinstance(claude_resp, dict):
                        claude_text = claude_resp.get("text", str(claude_resp))
                        if "error" in claude_resp and "429" in str(claude_resp.get("error")):
                            quota_hit = True
                    else:
                        claude_text = str(claude_resp)

                if quota_hit:
                    await self._handle_quota()
                    continue

                await self._send_to_telegram(f"Claude (Opus): {claude_text}")

                # Optional short sleep between cycles
                await asyncio.sleep(10)

            except Exception as e:
                logger.error(f"Error in parsing cycle: {e}")
                await asyncio.sleep(60)

    async def _handle_quota(self):
        await self._send_to_telegram("Квота исчерпана или достигнут лимит. Сон 5 часов...")
        try:
            # Sleep for 5 hours. We break it into smaller chunks to still check for stop event
            for _ in range(5 * 3600):
                if self._stop_event.is_set():
                    break
                await asyncio.sleep(1)
        except asyncio.CancelledError:
            pass

        if not self._stop_event.is_set():
            await self._send_to_telegram("Пробуждение после 5 часов сна. Возобновление работы...")

    async def _run(self):
        self._stop_event.clear()
        await self._send_to_telegram("🟢 Парсинг запущен.")
        await self._process_task()

    def start(self):
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run())

    async def stop(self):
        self._stop_event.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        await self._send_to_telegram("🔴 Парсинг остановлен.")
