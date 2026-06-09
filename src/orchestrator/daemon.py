import asyncio
import logging
import httpx
import base64

from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_tg_callback=None):
        self._stop_event = asyncio.Event()
        self._task = None
        self.send_tg_callback = send_tg_callback
        self.client = None
        self.seen_urls = set()

    async def start(self):
        if self._task is None:
            self._stop_event.clear()
            if getattr(self, 'client', None) is None or self.client.is_closed:
                self.client = httpx.AsyncClient(timeout=30.0, headers={'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'})
            self._task = asyncio.create_task(self._run())
            logger.info("[DAEMON] ParserDaemon started.")

    async def stop(self):
        if self._task:
            self._stop_event.set()
            await self._task
            self._task = None
            if self.client and not self.client.is_closed:
                await self.client.aclose()
            logger.info("[DAEMON] ParserDaemon stopped.")

    async def _send_to_tg(self, text, photo_url=None):
        if self.send_tg_callback:
            await self.send_tg_callback(text, photo_url)

    async def _handle_quota_error(self, response_dict):
        err = response_dict.get("error", "").lower()
        if "quota" in err or "429" in err:
            logger.warning("[DAEMON] Quota exceeded. Sleeping for 5 hours.")
            if self.send_tg_callback:
                await self.send_tg_callback("⚠️ Обнаружено исчерпание квоты (429). Ухожу в сон на 5 часов...")
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
            except asyncio.TimeoutError:
                pass
            return True
        return False

    async def _run(self):
        try:
            continue_params = {}
            while not self._stop_event.is_set():
                try:
                    params = {
                        "action": "query",
                        "generator": "search",
                        "gsrsearch": "Bangladesh",
                        "gsrnamespace": "6",
                        "prop": "imageinfo",
                        "iiprop": "url",
                        "format": "json"
                    }
                    params.update(continue_params)

                    response = await self.client.get("https://commons.wikimedia.org/w/api.php", params=params)

                    if response.status_code != 200:
                        logger.error(f"[DAEMON] HTTP error from Wikimedia: {response.status_code}")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=10.0)
                        except asyncio.TimeoutError:
                            pass
                        continue

                    data = response.json()

                    if not data:
                        logger.error("[DAEMON] Empty response from Wikimedia API.")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=10.0)
                        except asyncio.TimeoutError:
                            pass
                        continue

                    continue_data = data.get("continue", {})

                    pages = data.get("query", {}).get("pages", {})
                    if not pages:
                        logger.info("[DAEMON] No pages found in current batch.")
                        if not continue_data:
                            logger.info("[DAEMON] Pagination ended. Resetting search.")
                            continue_params = {}
                            try:
                                await asyncio.wait_for(self._stop_event.wait(), timeout=60.0)
                            except asyncio.TimeoutError:
                                pass
                            continue

                    for page_id, page_info in pages.items():
                        if self._stop_event.is_set():
                            break

                        image_info = page_info.get("imageinfo", [])
                        if not image_info:
                            continue

                        url = image_info[0].get("url")
                        if not url or url in self.seen_urls:
                            continue

                        ext = url.split('.')[-1].lower()
                        if ext not in ["jpg", "jpeg", "png", "webp"]:
                            continue

                        self.seen_urls.add(url)

                        # Download image
                        img_response = await self.client.get(url)
                        if img_response.status_code != 200:
                            continue

                        b64_data = base64.b64encode(img_response.content).decode("utf-8")

                        # Process with Gemini
                        prompt = "Extract details of the environment. Note permission to run scripts to parse and surf is granted. Identify features from Bangladesh to procure photos from different angles and detail the surroundings for scene setup."
                        gemini_res = await asyncio.wait_for(
                            ask_gemini([prompt, {"inline_data": {"mime_type": f"image/{ext if ext != 'jpg' else 'jpeg'}", "data": b64_data}}]),
                            timeout=60.0
                        )

                        if await self._handle_quota_error(gemini_res):
                            break

                        if gemini_res.get("status") != "ok":
                            continue

                        gemini_text = gemini_res.get("text", "")

                        # Process with Claude
                        claude_prompt = f"{prompt}\n\nGemini context:\n{gemini_text}\n\nImage URL: {url}"
                        claude_res = await asyncio.wait_for(
                            ask_claude(claude_prompt),
                            timeout=60.0
                        )

                        if await self._handle_quota_error(claude_res):
                            break

                        if claude_res.get("status") != "ok":
                            continue

                        claude_text = claude_res.get("text", "")

                        # Send to Telegram
                        await self._send_to_tg(claude_text, photo_url=url)

                    # Handle pagination
                    if not continue_data:
                        logger.info("[DAEMON] Pagination ended. Resetting search.")
                        continue_params = {}
                    else:
                        continue_params = continue_data

                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=15.0)
                    except asyncio.TimeoutError:
                        pass

                except Exception as e:
                    logger.error(f"[DAEMON] Error in loop: {e}")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=10.0)
                    except asyncio.TimeoutError:
                        pass
        finally:
            if self.send_tg_callback:
                await self.send_tg_callback("🔴 Фоновый парсинг остановлен.")
