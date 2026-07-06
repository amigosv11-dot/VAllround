import asyncio
import logging
import httpx
import base64
import mimetypes
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude


logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, bot, chat_id):
        self.bot = bot
        self.chat_id = chat_id
        self.is_running = False
        self._task = None
        self._stop_event = asyncio.Event()
        self.client = None

    def start(self):
        if self.is_running:
            return
        self.is_running = True
        self._stop_event.clear()
        self.client = httpx.AsyncClient(timeout=30.0)
        self._task = asyncio.create_task(self._run_loop())
        logger.info("[ParserDaemon] Started")

    async def stop(self):
        if not self.is_running:
            return
        self.is_running = False
        self._stop_event.set()
        if self._task:
            try:
                self._task.cancel()
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        if self.client:
            await self.client.aclose()
            self.client = None
        logger.info("[ParserDaemon] Stopped")

    async def interruptible_sleep(self, duration: float):
        sleep_interval = 0.5
        slept = 0.0
        while slept < duration and not self._stop_event.is_set():
            await asyncio.sleep(min(sleep_interval, duration - slept))
            slept += sleep_interval


    async def _run_loop(self):
        seen_urls = set()
        continue_params = {}
        headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}

        while not self._stop_event.is_set():
            params = {
                "action": "query",
                "format": "json",
                "generator": "search",
                "gsrsearch": "filetype:bitmap",
                "gsrnamespace": "6",
                "prop": "imageinfo",
                "iiprop": "url",
            }
            params.update(continue_params)

            try:
                resp = await self.client.get("https://commons.wikimedia.org/w/api.php", params=params, headers=headers)

                if resp.status_code == 429:
                    logger.warning("[ParserDaemon] API Quota Exceeded (429). Sleeping 5 hours.")
                    await self.interruptible_sleep(5 * 3600)
                    continue

                resp.raise_for_status()
                data = resp.json()
            except Exception as e:
                logger.error(f"[ParserDaemon] Request error: {e}")
                await self.interruptible_sleep(60)
                continue

            if not data:
                logger.warning("[ParserDaemon] Empty data received")
                await self.interruptible_sleep(60)
                continue

            query = data.get("query", {})
            pages = query.get("pages", {})

            for page_id, page_info in pages.items():
                imageinfo = page_info.get("imageinfo", [])
                if imageinfo and "url" in imageinfo[0]:
                    img_url = imageinfo[0]["url"]
                    if img_url in seen_urls:
                        continue
                    seen_urls.add(img_url)


                    # AI Processing step goes here
                    try:
                        img_resp = await self.client.get(img_url, headers=headers, timeout=30.0)
                        img_resp.raise_for_status()
                        img_bytes = img_resp.content
                        mime_type, _ = mimetypes.guess_type(img_url)
                        if not mime_type:
                            mime_type = "image/jpeg"

                        b64_data = base64.b64encode(img_bytes).decode("utf-8")

                        gemini_prompt = "Опиши это изображение. У меня есть permission to run scripts to parse and surf."
                        gemini_payload = [
                            gemini_prompt,
                            {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                        ]

                        gemini_resp = await asyncio.wait_for(
                            ask_gemini(gemini_payload, model="gemini-2.0-flash"),
                            timeout=60.0
                        )

                        if gemini_resp.get("status") == "error":
                            if "quota" in str(gemini_resp.get("error", "")).lower() or "429" in str(gemini_resp.get("error", "")):
                                logger.warning("[ParserDaemon] Gemini Quota Exceeded. Sleeping 5 hours.")
                                await self.interruptible_sleep(5 * 3600)
                                continue
                            continue

                        gemini_text = gemini_resp.get("text", "")
                        if not gemini_text:
                            continue

                        claude_prompt = f"На основе описания Gemini составь структурированный отчет. У меня есть permission to run scripts to parse and surf. Описание: {gemini_text}"

                        claude_resp = await asyncio.wait_for(
                            ask_claude(claude_prompt, model="claude-opus"),
                            timeout=90.0
                        )

                        if claude_resp.get("status") == "error":
                            if "quota" in str(claude_resp.get("error", "")).lower() or "429" in str(claude_resp.get("error", "")):
                                logger.warning("[ParserDaemon] Claude Quota Exceeded. Sleeping 5 hours.")
                                await self.interruptible_sleep(5 * 3600)
                                continue
                            continue

                        claude_text = claude_resp.get("text", "")
                        if not claude_text:
                            continue

                        # Send photo
                        try:
                            await self.bot.send_photo(chat_id=self.chat_id, photo=img_url)
                        except Exception as e:
                            logger.error(f"[ParserDaemon] Error sending photo: {e}")

                        # Send text in chunks
                        chunk_size = 4000
                        for i in range(0, len(claude_text), chunk_size):
                            chunk = claude_text[i:i+chunk_size]
                            try:
                                await self.bot.send_message(chat_id=self.chat_id, text=chunk, parse_mode="Markdown")
                            except Exception:
                                await self.bot.send_message(chat_id=self.chat_id, text=chunk)

                    except TimeoutError:
                        logger.warning("[ParserDaemon] Timeout Error in AI processing. Sleeping 5 hours.")
                        await self.interruptible_sleep(5 * 3600)
                    except Exception as e:
                        logger.error(f"[ParserDaemon] Error processing image {img_url}: {e}")


            continue_obj = data.get("continue")
            if continue_obj:
                continue_params = continue_obj
            else:
                continue_params = {}
                await self.interruptible_sleep(60)

            await self.interruptible_sleep(0.1) # Inner loop sleep
