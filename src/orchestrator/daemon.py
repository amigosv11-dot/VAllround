import asyncio
import logging
import httpx
import random
from src.worker.claude_worker import ask_claude
from src.worker.vision import process_pdf_from_url

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None
        self.seen_urls = set()
        self.client = None
        self.gsroffset = 0

    async def start(self):
        if getattr(self, 'client', None) and not self.client.is_closed:
            pass # Client exists and is open
        else:
            self.client = httpx.AsyncClient(timeout=30.0, headers={"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"})

        if self._task is None:
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run())

    async def stop(self):
        if self._task is not None:
            self._stop_event.set()
            await self._task
            self._task = None
            if self.client and not self.client.is_closed:
                await self.client.aclose()

    def _check_quota_error(self, response: dict) -> bool:
        if not isinstance(response, dict):
            return False

        status = response.get("status")
        error_msg = response.get("error", "").lower()

        if status == "error":
            if "429" in error_msg or "quota" in error_msg:
                return True
        return False

    async def _handle_quota_exhaustion(self):
        logger.warning("Quota exhausted. Sleeping for 5 hours.")
        try:
            await self.send_message_callback("⚠️ Квота API исчерпана. Парсер уходит в сон на 5 часов.")
        except Exception as e:
            logger.error(f"Failed to send quota message: {e}")

        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
        except asyncio.TimeoutError:
            pass

    async def _run(self):
        try:
            while not self._stop_event.is_set():
                await self._cycle()
                if self._stop_event.is_set():
                    break
        finally:
            try:
                await self.send_message_callback("🔴 ParserDaemon остановлен.")
            except Exception as e:
                logger.error(f"Error sending stop message: {e}")

    async def _cycle(self):
        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "generator": "search",
            "gsrsearch": "filetype:bitmap",
            "gsrnamespace": "6",
            "gsroffset": str(self.gsroffset),
            "gsrlimit": "50",
            "prop": "imageinfo",
            "iiprop": "url",
            "format": "json"
        }

        try:
            response = await self.client.get(url, params=params)
            response.raise_for_status()
            data = response.json()

            pages = data.get("query", {}).get("pages", {})
            if not pages:
                self.gsroffset = 0 # reset offset if no pages
                await asyncio.sleep(5)
                return

            self.gsroffset += 50

            image_urls = []
            for page_id, page_data in pages.items():
                imageinfo = page_data.get("imageinfo", [])
                if imageinfo:
                    img_url = imageinfo[0].get("url")
                    if img_url:
                        # explicitly check extensions
                        lower_url = img_url.lower()
                        if any(lower_url.endswith(ext) for ext in [".jpg", ".jpeg", ".png", ".webp"]):
                            image_urls.append(img_url)

            for img_url in image_urls:
                if self._stop_event.is_set():
                    break

                if img_url in self.seen_urls:
                    await asyncio.sleep(0.1) # yield
                    continue

                self.seen_urls.add(img_url)

                try:
                    # using process_pdf_from_url for image as it works with url
                    prompt_gemini = "Опиши это изображение в деталях."
                    logger.info(f"Asking Gemini about {img_url}")
                    gemini_response = await asyncio.wait_for(
                        process_pdf_from_url(img_url, prompt=prompt_gemini), timeout=300
                    )

                    if self._check_quota_error(gemini_response):
                        await self._handle_quota_exhaustion()
                        return # Restart outer loop

                    if isinstance(gemini_response, dict):
                        gemini_text = gemini_response.get("text", "")
                    else:
                        gemini_text = str(gemini_response)

                    if not gemini_text:
                         logger.info("Gemini returned empty text.")
                    else:
                         prompt_claude = f"Проанализируй это описание изображения и найди интересные факты: {gemini_text}"
                         logger.info("Asking Claude Opus")
                         claude_response = await asyncio.wait_for(
                             ask_claude(prompt_claude, model="claude-opus-4"), timeout=300
                         )

                         if self._check_quota_error(claude_response):
                             await self._handle_quota_exhaustion()
                             return # Restart outer loop

                         if isinstance(claude_response, dict):
                             claude_text = claude_response.get("text", "")
                         else:
                             claude_text = str(claude_response)
                         logger.info(f"Claude returned {len(claude_text)} chars.")
                except asyncio.TimeoutError:
                    logger.warning("Timeout while processing model requests.")
                except Exception as e:
                    logger.error(f"Error during model processing: {e}")

                await asyncio.sleep(2) # delay between items

        except Exception as e:
            logger.error(f"Error fetching from Wikimedia: {e}")
            await asyncio.sleep(5)
