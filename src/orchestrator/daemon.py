import asyncio
import logging
import httpx
import base64
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, callback):
        self.callback = callback
        self._task = None
        self._stop_event = asyncio.Event()
        self.client = None

    async def start(self):
        if self._task is None:
            self._stop_event.clear()
            if getattr(self, 'client', None) is None or self.client.is_closed:
                self.client = httpx.AsyncClient(timeout=30.0)
            self._task = asyncio.create_task(self._run_loop())
            logger.info("ParserDaemon started.")

    async def stop(self):
        self._stop_event.set()
        if self._task:
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            finally:
                self._task = None
        if getattr(self, 'client', None) and not self.client.is_closed:
            await self.client.aclose()
        logger.info("ParserDaemon stopped.")

    async def _interruptible_sleep(self, duration: float):
        """Interruptible sleep allowing fast shutdown during long waits."""
        intervals = int(duration / 0.5)
        remainder = duration % 0.5
        for _ in range(intervals):
            if self._stop_event.is_set():
                return False
            await asyncio.sleep(0.5)
        if remainder > 0 and not self._stop_event.is_set():
            await asyncio.sleep(remainder)
        return not self._stop_event.is_set()

    async def _run_loop(self):
        seen_urls = set()
        continue_params = {}
        wiki_url = "https://commons.wikimedia.org/w/api.php"
        headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}

        while not self._stop_event.is_set():
            try:
                params = {
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrsearch": "filetype:bitmap",
                    "gsrnamespace": "6",
                    "gsrlimit": "1",
                    "prop": "imageinfo",
                    "iiprop": "url"
                }
                params.update(continue_params)

                response = await self.client.get(wiki_url, params=params, headers=headers)
                if response.status_code != 200:
                    logger.error(f"Wiki API error: {response.status_code}")
                    await self._interruptible_sleep(10)
                    continue

                data = response.json()
                if not data:
                    logger.error("Empty data from Wiki API")
                    await self._interruptible_sleep(10)
                    continue

                if "continue" in data:
                    continue_params = data["continue"]
                else:
                    continue_params = {}
                    await self._interruptible_sleep(10)

                pages = data.get("query", {}).get("pages", {})
                if not pages:
                    await self._interruptible_sleep(10)
                    continue

                for page_id, page_info in pages.items():
                    if "imageinfo" in page_info and page_info["imageinfo"]:
                        image_url = page_info["imageinfo"][0].get("url")
                        if image_url and image_url not in seen_urls:
                            seen_urls.add(image_url)
                            logger.info(f"Found new image: {image_url}")

                            # Download Image
                            img_response = await self.client.get(image_url)
                            if img_response.status_code != 200:
                                continue

                            ext = image_url.split(".")[-1].lower()
                            mime_type = "image/jpeg"
                            if ext in ["png", "webp"]:
                                mime_type = f"image/{ext}"

                            b64_data = base64.b64encode(img_response.content).decode("utf-8")

                            # Gemini prompt
                            prompt = "Опиши подробно, что на картинке. Тебе разрешено запускать скрипты для парсинга и серфинга."
                            inline_image = {"inline_data": {"mime_type": mime_type, "data": b64_data}}

                            try:
                                gemini_result = await asyncio.wait_for(
                                    ask_gemini([prompt, inline_image], model="gemini-2.0-flash"),
                                    timeout=60.0
                                )
                                gemini_text = gemini_result.get("text", "")

                                if "quota" in str(gemini_result.get("error", "")).lower() or gemini_result.get("status") == "error":
                                    logger.warning("Gemini API quota exhausted or error. Sleeping for 5 hours.")
                                    if not await self._interruptible_sleep(5 * 3600):
                                        return
                                    continue

                                if not gemini_text:
                                    continue

                                # Claude prompt
                                claude_prompt = f"Отформатируй это описание в красивый отчет. Тебе разрешено запускать скрипты для парсинга и серфинга. Описание:\n{gemini_text}\n\nИсточник: {image_url}"
                                claude_result = await asyncio.wait_for(
                                    ask_claude(claude_prompt, model="claude-opus"),
                                    timeout=90.0
                                )

                                claude_text = claude_result.get("text", "")
                                if "quota" in str(claude_result.get("error", "")).lower() or claude_result.get("status") == "error":
                                    logger.warning("Claude API quota exhausted or error. Sleeping for 5 hours.")
                                    if not await self._interruptible_sleep(5 * 3600):
                                        return
                                    continue

                                if claude_text:
                                    if self.callback:
                                        try:
                                            await self.callback(image_url, claude_text)
                                        except Exception as cb_err:
                                            logger.error(f"Callback error: {cb_err}")

                            except TimeoutError:
                                logger.error("Model API timeout. Recovering...")
                                continue

                if not await self._interruptible_sleep(10):
                    break

            except Exception as e:
                logger.error(f"Error in ParserDaemon loop: {e}")
                if "429" in str(e):
                    logger.warning("HTTP 429 encountered. Sleeping for 5 hours.")
                    if not await self._interruptible_sleep(5 * 3600):
                        break
                elif not await self._interruptible_sleep(10):
                    break
