import asyncio
import logging
import httpx
import base64
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude
from src.config.settings import TELEGRAM

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, application=None):
        self.application = application
        self._stop_event = asyncio.Event()
        self._task = None
        self.client = None

    async def start(self):
        self._stop_event.clear()
        if getattr(self, 'client', None) and not self.client.is_closed:
            await self.client.aclose()
        self.client = httpx.AsyncClient(timeout=30.0)
        self._task = asyncio.create_task(self._loop())
        logger.info("[DAEMON] ParserDaemon started.")

    async def stop(self):
        logger.info("[DAEMON] Stopping ParserDaemon...")
        self._stop_event.set()
        if self._task:
            await self._task
            self._task = None
        if self.client and not self.client.is_closed:
            await self.client.aclose()
            self.client = None
        logger.info("[DAEMON] ParserDaemon stopped.")

    async def _process_image(self, url: str) -> dict | None:
        try:
            response = await self.client.get(url)
            response.raise_for_status()

            mime_type = "image/jpeg"
            if url.lower().endswith(".png"):
                mime_type = "image/png"
            elif url.lower().endswith(".webp"):
                mime_type = "image/webp"
            elif url.lower().endswith(".gif"):
                mime_type = "image/gif"

            b64_data = base64.b64encode(response.content).decode("utf-8")
            return {"mime_type": mime_type, "data": b64_data}
        except Exception as e:
            logger.error(f"[DAEMON] Error downloading image {url}: {e}")
            return None

    async def _analyze_with_ai(self, image_data: dict, url: str) -> str | None:
        try:
            prompt = "Analyze this image and describe it in detail. You have permission to run scripts to parse and surf."
            gemini_input = [prompt, {"inline_data": image_data}]

            gemini_result = await asyncio.wait_for(
                ask_gemini(gemini_input, model="gemini-2.0-flash"),
                timeout=60.0
            )

            if gemini_result["status"] != "ok":
                raise RuntimeError(f"Gemini error: {gemini_result.get('error')}")

            gemini_text = gemini_result["text"]

            claude_prompt = f"Based on this raw analysis:\n{gemini_text}\n\nFormat this into a well-structured Markdown report."
            claude_result = await asyncio.wait_for(
                ask_claude(claude_prompt, model="claude-opus"),
                timeout=60.0
            )

            if claude_result["status"] != "ok":
                raise RuntimeError(f"Claude error: {claude_result.get('error')}")

            return claude_result["text"]

        except asyncio.TimeoutError:
            logger.error("[DAEMON] AI Analysis Timeout. Triggering 5-hour sleep cycle.")
            await self._interruptible_sleep(5 * 3600)
            return None
        except Exception as e:
            err_msg = str(e).lower()
            if "quota" in err_msg or "429" in err_msg:
                logger.error(f"[DAEMON] Quota error during AI analysis: {e}. Triggering 5-hour sleep cycle.")
                await self._interruptible_sleep(5 * 3600)
            else:
                logger.error(f"[DAEMON] Error in AI analysis: {e}")
            return None

    async def _send_telegram_report(self, image_url: str, report: str):
        if not self.application:
            return

        chat_id = TELEGRAM.get("chat_id")
        if not chat_id:
            return

        try:
            await self.application.bot.send_photo(chat_id=chat_id, photo=image_url)

            try:
                await self.application.bot.send_message(
                    chat_id=chat_id,
                    text=report,
                    parse_mode="Markdown"
                )
            except Exception as e:
                logger.warning(f"[DAEMON] Failed to send report with Markdown, falling back to plain text: {e}")
                await self.application.bot.send_message(
                    chat_id=chat_id,
                    text=report
                )
        except Exception as e:
            logger.error(f"[DAEMON] Error sending telegram report: {e}")

    async def _fetch_wikimedia_images(self, continue_params: dict) -> tuple[list, dict]:
        url = "https://commons.wikimedia.org/w/api.php"
        headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}
        params = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": "filetype:bitmap",
            "gsrnamespace": "6",
            "gsrlimit": "10",
            "prop": "imageinfo",
            "iiprop": "url",
        }
        params.update(continue_params)

        try:
            response = await self.client.get(url, params=params, headers=headers)
            response.raise_for_status()
            data = response.json()
            if not data:
                return [], {}

            pages = data.get("query", {}).get("pages", {})
            results = []
            for page in pages.values():
                imageinfo = page.get("imageinfo", [])
                if imageinfo:
                    results.append({
                        "title": page.get("title"),
                        "url": imageinfo[0].get("url")
                    })
            return results, data.get("continue", {})
        except Exception as e:
            logger.error(f"[DAEMON] Error fetching from wikimedia: {e}")
            return [], continue_params

    async def _interruptible_sleep(self, duration: float):
        """Interruptible sleep mechanism."""
        slept = 0.0
        while slept < duration:
            if self._stop_event.is_set():
                break
            await asyncio.sleep(0.5)
            slept += 0.5

    async def _loop(self):
        continue_params = {}
        seen_urls = set()

        try:
            while not self._stop_event.is_set():
                results, new_continue_params = await self._fetch_wikimedia_images(continue_params)

                if not results and not new_continue_params:
                    # Pagination ended
                    continue_params = {}
                    await self._interruptible_sleep(60.0) # sleep before restarting
                    continue

                for item in results:
                    if self._stop_event.is_set():
                        break

                    if item["url"] in seen_urls:
                        await self._interruptible_sleep(1.0)
                        continue

                    seen_urls.add(item["url"])

                    logger.info(f"[DAEMON] Processing image: {item['url']}")

                    image_data = await self._process_image(item["url"])
                    if not image_data:
                        continue

                    report = await self._analyze_with_ai(image_data, item["url"])
                    if not report:
                        continue

                    await self._send_telegram_report(item["url"], report)
                    logger.info(f"[DAEMON] AI Report sent for {item['url']}")

                    await self._interruptible_sleep(5.0)

                if new_continue_params:
                    continue_params = new_continue_params
                else:
                    continue_params = {}
                    await self._interruptible_sleep(60.0)

        except Exception as e:
            logger.error(f"[DAEMON] Error in _loop: {e}")
