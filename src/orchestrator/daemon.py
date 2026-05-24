import asyncio
import logging
import base64
import httpx
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback=None):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None
        self.seen_urls = set()
        self.client = None

    async def _safe_send_message(self, text):
        if self.send_message_callback:
            try:
                await self.send_message_callback(text)
            except Exception as e:
                logger.error(f"[ParserDaemon] Error sending message: {e}")

    def start(self):
        if self._task is None:
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run())
            logger.info("[ParserDaemon] Started.")
            return True
        return False

    def stop(self):
        self._stop_event.set()
        logger.info("[ParserDaemon] Stop signal sent.")

    async def _run(self):
        await self._safe_send_message("Запуск парсинга и серфинга (Джемини и Клод)...")

        # Instantiate httpx client inside task
        if getattr(self, 'client', None) and not self.client.is_closed:
            await self.client.aclose()
        self.client = httpx.AsyncClient(timeout=30.0)

        # Pagination for wikimedia commons
        gsroffset = 0

        try:
            while not self._stop_event.is_set():
                url = "https://commons.wikimedia.org/w/api.php"
                params = {
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": "filetype:bitmap",
                    "gsrnamespace": "6",
                    "gsroffset": gsroffset,
                    "prop": "imageinfo",
                    "iiprop": "url",
                    "format": "json"
                }
                headers = {
                    "User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"
                }

                try:
                    resp = await self.client.get(url, params=params, headers=headers)
                    if resp.status_code != 200:
                        logger.error(f"Wikimedia API returned {resp.status_code}")
                        await asyncio.sleep(5)
                        continue

                    data = resp.json()
                    if not data:
                        logger.warning("Empty response from Wikimedia API.")
                        await asyncio.sleep(5)
                        continue

                    query_data = data.get("query")
                    if not query_data:
                        logger.warning("No 'query' object in response.")
                        await asyncio.sleep(5)
                        continue

                    pages = query_data.get("pages", {})
                    if not pages:
                        logger.warning("No pages found.")
                        await asyncio.sleep(5)
                        continue

                    # Process items
                    for page_id, page_info in pages.items():
                        if self._stop_event.is_set():
                            break

                        imageinfo = page_info.get("imageinfo")
                        if not imageinfo:
                            continue

                        img_url = imageinfo[0].get("url")
                        if not img_url or img_url in self.seen_urls:
                            continue

                        # Check extension
                        ext = img_url.split(".")[-1].lower()
                        if ext not in ["jpg", "jpeg", "png", "webp"]:
                            continue

                        self.seen_urls.add(img_url)

                        # Try Claude
                        try:
                            claude_prompt = "Что на этом изображении? " + img_url
                            logger.info(f"[ParserDaemon] Asking Claude for {img_url}")
                            claude_resp = await ask_claude(claude_prompt, model="claude-opus-4-20250514")

                            if self._is_quota_error(claude_resp):
                                logger.warning("[ParserDaemon] Claude quota exceeded. Sleeping for 5 hours.")
                                await self._safe_send_message("Квота Claude исчерпана. Пауза на 5 часов...")
                                try:
                                    await asyncio.wait_for(self._stop_event.wait(), timeout=18000.0)
                                except asyncio.TimeoutError:
                                    pass
                                continue # Continue next cycle after waking up

                        except Exception as e:
                            logger.error(f"[ParserDaemon] Claude error: {e}")

                        # Try Gemini
                        try:
                            # Fetch image bytes
                            img_resp = await self.client.get(img_url)
                            if img_resp.status_code == 200:
                                b64_data = base64.b64encode(img_resp.content).decode("utf-8")
                                mime_type = f"image/{ext if ext != 'jpg' else 'jpeg'}"
                                gemini_prompt = [
                                    "Опиши это изображение детально.",
                                    {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                                ]
                                logger.info(f"[ParserDaemon] Asking Gemini for {img_url}")
                                gemini_resp = await ask_gemini(gemini_prompt, model="gemini-2.0-flash")

                                if self._is_quota_error(gemini_resp):
                                    logger.warning("[ParserDaemon] Gemini quota exceeded. Sleeping for 5 hours.")
                                    await self._safe_send_message("Квота Gemini исчерпана. Пауза на 5 часов...")
                                    try:
                                        await asyncio.wait_for(self._stop_event.wait(), timeout=18000.0)
                                    except asyncio.TimeoutError:
                                        pass
                                    continue
                        except Exception as e:
                            logger.error(f"[ParserDaemon] Gemini error: {e}")

                        await asyncio.sleep(1) # Delay between processing items

                    # Handle pagination
                    continue_data = data.get("continue")
                    if continue_data and "gsroffset" in continue_data:
                        gsroffset = continue_data["gsroffset"]
                    else:
                        gsroffset = 0 # reset if no pagination

                except Exception as e:
                    logger.error(f"[ParserDaemon] Loop error: {e}")

                await asyncio.sleep(2) # Small delay at end of page loop

        finally:
            self._task = None
            if self.client and not self.client.is_closed:
                await self.client.aclose()
            await self._safe_send_message("Парсинг остановлен.")

    def _is_quota_error(self, resp):
        if isinstance(resp, str):
            text_to_check = resp.lower()
            return '429' in text_to_check or 'quota' in text_to_check
        elif isinstance(resp, dict):
            status = resp.get("status", "")
            error_msg = str(resp.get("error", "")).lower()
            return status == "error" and ('429' in error_msg or 'quota' in error_msg)
        return False
