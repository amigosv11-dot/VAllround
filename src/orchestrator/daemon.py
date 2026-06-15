import asyncio
import logging
import httpx
import base64
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, callback=None):
        self.callback = callback
        self._stop_event = asyncio.Event()
        self._task = None
        self.seen_urls = set()
        self.client = None

    async def start(self):
        if self._task is None:
            self._stop_event.clear()
            if self.client is None or getattr(self.client, 'is_closed', False):
                self.client = httpx.AsyncClient(
                    timeout=30.0,
                    headers={"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}
                )
            self._task = asyncio.create_task(self._loop())
            logger.info("[DAEMON] Parser daemon started.")

    async def stop(self):
        logger.info("[DAEMON] Stopping parser daemon...")
        self._stop_event.set()
        if self._task:
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            finally:
                self._task = None
        if self.client and not getattr(self.client, 'is_closed', False):
            await self.client.aclose()
        logger.info("[DAEMON] Parser daemon stopped.")

    async def _handle_quota_exhaustion(self):
        logger.warning("[DAEMON] Quota exhausted. Sleeping for 5 hours.")
        # 5 hours = 5 * 60 * 60 = 18000 seconds
        # Sleep in chunks to allow graceful shutdown
        for _ in range(18000):
            if self._stop_event.is_set():
                break
            await asyncio.sleep(1)

    async def _loop(self):
        continue_params = {}
        while not self._stop_event.is_set():
            try:
                params = {
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrsearch": "filetype:bitmap",
                    "gsrnamespace": "6",
                    "gsrlimit": "10",
                    "prop": "imageinfo",
                    "iiprop": "url|mime"
                }
                params.update(continue_params)

                logger.info(f"[DAEMON] Querying Wikimedia Commons with params: {params}")

                resp = await self.client.get("https://commons.wikimedia.org/w/api.php", params=params)
                resp.raise_for_status()
                data = resp.json()

                if not data:
                    logger.warning("[DAEMON] Empty response from Wikimedia Commons.")
                    for _ in range(60):
                        if self._stop_event.is_set(): break
                        await asyncio.sleep(1)
                    continue

                pages = data.get("query", {}).get("pages", {})
                for page_id, page_info in pages.items():
                    if self._stop_event.is_set():
                        break

                    imageinfo = page_info.get("imageinfo", [])
                    if not imageinfo:
                        continue

                    url = imageinfo[0].get("url")
                    mime = imageinfo[0].get("mime", "image/jpeg")

                    if not url or url in self.seen_urls:
                        continue

                    self.seen_urls.add(url)
                    logger.info(f"[DAEMON] Processing image: {url}")

                    # 1. Download Image
                    try:
                        img_resp = await self.client.get(url, timeout=30.0)
                        img_resp.raise_for_status()
                        img_bytes = img_resp.content
                    except Exception as e:
                        logger.error(f"[DAEMON] Failed to download image {url}: {e}")
                        continue

                    # 2. Gemini Analysis
                    b64_data = base64.b64encode(img_bytes).decode('utf-8')
                    gemini_prompt = "Опиши это изображение подробно. У тебя есть разрешение на выполнение скриптов для парсинга и серфинга."
                    gemini_payload = [
                        gemini_prompt,
                        {"inline_data": {"mime_type": mime, "data": b64_data}}
                    ]

                    try:
                        gemini_res = await asyncio.wait_for(
                            ask_gemini(question=gemini_payload, model="gemini-2.0-flash"),
                            timeout=60.0
                        )
                    except asyncio.TimeoutError:
                        logger.error("[DAEMON] Gemini API hung (TimeoutError). Restarting cycle.")
                        continue

                    if "429" in str(gemini_res.get("error", "")) or "quota" in str(gemini_res.get("error", "")).lower():
                        await self._handle_quota_exhaustion()
                        continue

                    gemini_text = gemini_res.get("text", "")
                    if not gemini_text:
                        logger.warning("[DAEMON] Gemini returned empty text.")
                        continue

                    # 3. Claude Analysis
                    claude_prompt = f"На основе описания: '{gemini_text}' составь финальный структурированный отчет об изображении (URL: {url}). У тебя есть разрешение на выполнение скриптов для парсинга и серфинга."
                    try:
                        claude_res = await asyncio.wait_for(
                            ask_claude(question=claude_prompt, model="claude-opus"),
                            timeout=60.0
                        )
                    except asyncio.TimeoutError:
                        logger.error("[DAEMON] Claude API hung (TimeoutError). Restarting cycle.")
                        continue

                    if "429" in str(claude_res.get("error", "")) or "quota" in str(claude_res.get("error", "")).lower():
                        await self._handle_quota_exhaustion()
                        continue

                    claude_text = claude_res.get("text", "")
                    if not claude_text:
                        logger.warning("[DAEMON] Claude returned empty text.")
                        continue

                    logger.info(f"[DAEMON] Successfully processed {url}")

                    if self.callback:
                        await self.callback(url, claude_text)

                    await asyncio.sleep(5)

                if "continue" in data:
                    continue_params = data["continue"]
                else:
                    logger.info("[DAEMON] Reached end of Wikimedia results. Restarting search.")
                    continue_params = {}
                    for _ in range(60):
                        if self._stop_event.is_set(): break
                        await asyncio.sleep(1)

            except Exception as e:
                logger.error(f"[DAEMON] Error in main loop: {e}")
                for _ in range(60):
                    if self._stop_event.is_set(): break
                    await asyncio.sleep(1)
            finally:
                if not self._stop_event.is_set():
                    await asyncio.sleep(5) # ensure inner sleep mechanism

async def send_to_telegram(app_bot, chat_id, photo_url, text):
    """Отправка результатов в Telegram (без создания новой сессии)."""
    try:
        await app_bot.send_photo(chat_id=chat_id, photo=photo_url)
    except Exception as e:
        logger.error(f"[DAEMON] Failed to send photo to Telegram: {e}")

    try:
        await app_bot.send_message(chat_id=chat_id, text=text, parse_mode="Markdown")
    except Exception as e:
        logger.warning(f"[DAEMON] Markdown parse error, trying plain text. Error: {e}")
        try:
            await app_bot.send_message(chat_id=chat_id, text=text)
        except Exception as inner_e:
            logger.error(f"[DAEMON] Failed to send text message to Telegram: {inner_e}")
