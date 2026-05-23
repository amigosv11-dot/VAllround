import asyncio
import logging
import httpx
from typing import Callable, Awaitable

from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback: Callable[[str], Awaitable[None]]):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None
        self.client = None
        self.seen_urls = set()
        self.gsroffset = 0

    async def start(self):
        if self._task is None:
            self._stop_event.clear()
            if getattr(self, 'client', None) and self.client.is_closed:
                self.client = httpx.AsyncClient(headers={"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"})
            else:
                self.client = httpx.AsyncClient(headers={"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"})
            self._task = asyncio.create_task(self._loop())

    async def stop(self):
        self._stop_event.set()
        if self._task is not None:
            await self._task
            self._task = None
        if self.client and not self.client.is_closed:
            await self.client.aclose()

    async def _loop(self):
        try:
            while not self._stop_event.is_set():
                await asyncio.sleep(1)

                try:
                    resp = await self.client.get(
                        "https://commons.wikimedia.org/w/api.php",
                        params={
                            "action": "query",
                            "generator": "search",
                            "gsrsearch": "random",
                            "gsrnamespace": "6",
                            "gsroffset": self.gsroffset,
                            "prop": "imageinfo",
                            "iiprop": "url",
                            "format": "json"
                        }
                    )
                    resp.raise_for_status()
                    data = resp.json()
                except Exception as e:
                    logger.error(f"Error fetching from Wikimedia Commons: {e}")
                    await asyncio.sleep(10)
                    continue

                if not data or "query" not in data or "pages" not in data["query"]:
                    await asyncio.sleep(10)
                    continue

                pages = data["query"]["pages"]
                for page_id, page_data in pages.items():
                    if self._stop_event.is_set():
                        break

                    if "imageinfo" not in page_data or not page_data["imageinfo"]:
                        continue

                    image_url = page_data["imageinfo"][0]["url"]
                    if image_url in self.seen_urls:
                        continue

                    ext = image_url.split('.')[-1].lower()
                    if ext not in ['jpg', 'jpeg', 'png', 'webp']:
                        continue

                    self.seen_urls.add(image_url)

                    # Prompt models
                    prompt = f"Проанализируй это изображение ({image_url}). разрешаю запуск скриптов"

                    try:
                        # Download image for Gemini
                        img_resp = await self.client.get(image_url, timeout=30.0)
                        img_resp.raise_for_status()
                        import base64
                        b64_data = base64.b64encode(img_resp.content).decode("utf-8")

                        # Gemini
                        gemini_contents = [
                            {
                                "role": "user",
                                "parts": [
                                    {"text": prompt},
                                    {"inline_data": {"mime_type": f"image/{'jpeg' if ext == 'jpg' else ext}", "data": b64_data}},
                                ],
                            }
                        ]
                        gemini_task = ask_gemini(gemini_contents, model="gemini-2.0-flash")
                        gemini_res = await asyncio.wait_for(gemini_task, timeout=300)

                        # Claude
                        claude_task = ask_claude(prompt, model="claude-3-opus-20240229")
                        claude_res = await asyncio.wait_for(claude_task, timeout=300)

                        if (isinstance(gemini_res, dict) and (gemini_res.get("status") == "error" and "429" in str(gemini_res.get("error", "")) or "quota" in str(gemini_res.get("error", "")).lower())) or \
                           (isinstance(claude_res, dict) and (claude_res.get("status") == "error" and "429" in str(claude_res.get("error", "")) or "quota" in str(claude_res.get("error", "")).lower())):

                            try:
                                await self.send_message_callback("Квота исчерпана, засыпаю на 5 часов...")
                            except Exception as e:
                                logger.error(f"Callback error: {e}")

                            try:
                                await asyncio.wait_for(self._stop_event.wait(), timeout=18000) # 5 hours
                            except asyncio.TimeoutError:
                                pass
                            continue

                    except asyncio.TimeoutError:
                        logger.warning("Model request timed out, restarting.")
                        continue
                    except Exception as e:
                        logger.error(f"Model request error: {e}")
                        continue

                self.gsroffset += 10
        finally:
            try:
                await self.send_message_callback("Остановка парсинга...")
            except Exception as e:
                logger.error(f"Callback error during shutdown: {e}")
