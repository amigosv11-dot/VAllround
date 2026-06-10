import asyncio
import logging
import base64
import httpx

from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, callback):
        self._stop_event = asyncio.Event()
        self._task = None
        self.callback = callback
        self.seen_urls = set()
        self.client = None

    def start(self):
        if self._task is None:
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run())
            logger.info("[DAEMON] Parser daemon started.")

    def stop(self):
        logger.info("[DAEMON] Stopping parser daemon...")
        self._stop_event.set()

    async def _run(self):
        if not getattr(self, 'client', None) or self.client.is_closed:
            self.client = httpx.AsyncClient(timeout=30.0, headers={'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'})

        continue_params = {}

        try:
            while not self._stop_event.is_set():
                url = "https://commons.wikimedia.org/w/api.php"
                params = {
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": "filetype:bitmap",
                    "gsrnamespace": "6",
                    "prop": "imageinfo",
                    "iiprop": "url",
                    "format": "json"
                }
                params.update(continue_params)

                try:
                    response = await self.client.get(url, params=params, timeout=30.0)
                    response.raise_for_status()
                    data = response.json()

                    if not data:
                        logger.warning("[DAEMON] Empty response from Wikimedia API.")
                        await asyncio.sleep(60)
                        continue

                    pages = data.get("query", {}).get("pages", {})

                    for page_id, page_info in pages.items():
                        if self._stop_event.is_set():
                            break

                        image_info = page_info.get("imageinfo", [])
                        if not image_info:
                            continue

                        image_url = image_info[0].get("url")
                        if not image_url or image_url in self.seen_urls:
                            continue

                        self.seen_urls.add(image_url)
                        logger.info(f"[DAEMON] Processing image: {image_url}")

                        try:
                            img_response = await self.client.get(image_url, timeout=30.0)
                            img_response.raise_for_status()
                            img_bytes = img_response.content
                            b64_data = base64.b64encode(img_bytes).decode("utf-8")

                            # Gemini prompt
                            gemini_prompt = "Опиши это изображение. У тебя есть разрешение на выполнение скриптов для парсинга и серфинга."
                            gemini_input = [
                                gemini_prompt,
                                {"inline_data": {"mime_type": "image/jpeg", "data": b64_data}}
                            ]

                            gemini_result = await asyncio.wait_for(ask_gemini(gemini_input, "gemini-2.0-flash"), timeout=60.0)
                            gemini_text = gemini_result.get("text", "")

                            # Check quota
                            if gemini_result.get("status") == "error" and ("429" in str(gemini_result.get("error")) or "quota" in str(gemini_result.get("error")).lower()):
                                logger.error("[DAEMON] Quota exceeded on Gemini. Sleeping for 5 hours.")
                                try:
                                    await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                                except asyncio.TimeoutError:
                                    pass
                                continue

                            if not gemini_text:
                                continue

                            # Claude prompt
                            claude_prompt = f"На основе этого описания от Gemini, сделай структурированный отчет. Изображение: {image_url}\nОписание: {gemini_text}"
                            claude_result = await asyncio.wait_for(ask_claude(claude_prompt, "claude-opus"), timeout=60.0)
                            claude_text = claude_result.get("text", "")

                            if claude_result.get("status") == "error" and ("429" in str(claude_result.get("error")) or "quota" in str(claude_result.get("error")).lower()):
                                logger.error("[DAEMON] Quota exceeded on Claude. Sleeping for 5 hours.")
                                try:
                                    await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                                except asyncio.TimeoutError:
                                    pass
                                continue

                            if claude_text:
                                try:
                                    await self.callback(claude_text, parse_mode="Markdown")
                                except Exception as cb_err:
                                    logger.warning(f"[DAEMON] Markdown error: {cb_err}. Fallback to plain text.")
                                    await self.callback(claude_text)

                        except asyncio.TimeoutError:
                            logger.error("[DAEMON] TimeoutError during processing. Restarting cycle.")
                        except Exception as e:
                            logger.error(f"[DAEMON] Error processing image {image_url}: {e}")

                        # Small delay between items
                        await asyncio.sleep(2)

                    if "continue" in data:
                        continue_params = data["continue"]
                    else:
                        continue_params = {}
                        await asyncio.sleep(30)

                except httpx.HTTPStatusError as e:
                    if e.response.status_code == 429:
                        logger.error("[DAEMON] 429 from Wikimedia. Sleeping for 5 hours.")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                        except asyncio.TimeoutError:
                            pass
                    else:
                        logger.error(f"[DAEMON] HTTP Error from Wikimedia: {e}")
                        await asyncio.sleep(60)
                except Exception as e:
                    logger.error(f"[DAEMON] Error fetching from Wikimedia: {e}")
                    await asyncio.sleep(60)

        finally:
            if self.client and not self.client.is_closed:
                await self.client.aclose()
            logger.info("[DAEMON] Parser daemon stopped.")
            self._task = None
