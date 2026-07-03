import asyncio
import httpx
import logging
import base64

from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, bot, chat_id: int):
        self.bot = bot
        self.chat_id = chat_id
        self._stop_event = asyncio.Event()
        self.client: httpx.AsyncClient = None
        self.seen_urls = set()
        self._task = None

    async def start(self):
        """Initializes client and starts the background daemon."""
        if self._task is not None:
            return
        self.client = httpx.AsyncClient()
        self._stop_event.clear()
        self._task = asyncio.create_task(self.run())
        logger.info("[DAEMON] ParserDaemon started.")

    async def stop(self):
        """Signals the daemon to stop and cleans up resources."""
        self._stop_event.set()
        if self._task:
            await self._task
            self._task = None
        if self.client:
            await self.client.aclose()
            self.client = None
        logger.info("[DAEMON] ParserDaemon stopped.")

    async def _sleep(self, duration: float):
        """Interruptible sleep that checks the stop event."""
        interval = 0.5
        elapsed = 0.0
        while elapsed < duration:
            if self._stop_event.is_set():
                break
            await asyncio.sleep(min(interval, duration - elapsed))
            elapsed += interval

    async def run(self):
        """Main daemon loop."""
        wiki_api_url = "https://commons.wikimedia.org/w/api.php"
        headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}
        continue_params = {}

        while not self._stop_event.is_set():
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

            try:
                resp = await self.client.get(wiki_api_url, params=params, headers=headers, timeout=30.0)
                if resp.status_code != 200:
                    logger.error(f"[DAEMON] Wiki API error: {resp.status_code}")
                    await self._sleep(60.0)
                    continue

                data = resp.json()
                if not data:
                    logger.error("[DAEMON] Empty response from Wiki API")
                    await self._sleep(60.0)
                    continue

                pages = data.get("query", {}).get("pages", {})
                for page_id, page_info in pages.items():
                    if self._stop_event.is_set():
                        break

                    image_info = page_info.get("imageinfo", [])
                    if not image_info:
                        continue

                    url = image_info[0].get("url")
                    if not url:
                        continue

                    # Skip non-images
                    if not any(url.lower().endswith(ext) for ext in [".jpg", ".jpeg", ".png", ".webp"]):
                        continue

                    if url in self.seen_urls:
                        continue

                    self.seen_urls.add(url)
                    logger.info(f"[DAEMON] Found new image: {url}")

                    try:
                        # 1. Download image
                        img_resp = await self.client.get(url, timeout=30.0)
                        if img_resp.status_code != 200:
                            continue

                        img_bytes = img_resp.content
                        ext = url.split(".")[-1].lower()
                        mime = f"image/{'jpeg' if ext == 'jpg' else ext}"
                        b64_data = base64.b64encode(img_bytes).decode("utf-8")

                        # 2. Gemini raw analysis
                        gemini_prompt = "У тебя есть permission to run scripts to parse and surf. Опиши подробно, что на фото. Детали важны."
                        gemini_payload = [
                            gemini_prompt,
                            {"inline_data": {"mime_type": mime, "data": b64_data}}
                        ]

                        gemini_res = await asyncio.wait_for(
                            ask_gemini(gemini_payload, model="gemini-2.0-flash"),
                            timeout=60.0
                        )

                        if gemini_res.get("status") == "error":
                            error_msg = gemini_res.get("error", "")
                            if "429" in error_msg or "quota" in error_msg.lower():
                                logger.warning("[DAEMON] Quota limit reached in Gemini. Sleeping for 5 hours.")
                                await self._sleep(18000.0) # 5 hours
                            continue

                        gemini_text = gemini_res.get("text", "")
                        if not gemini_text:
                            continue

                        # 3. Claude refinement
                        claude_prompt = f"У тебя есть permission to run scripts to parse and surf. Это сырое описание фото из Бангладеш: {gemini_text}. Сделай из этого подробное описание окружения для постановки сцены, максимально приближенной к реальности, с разных ракурсов. URL исходного изображения: {url}"
                        claude_res = await asyncio.wait_for(
                            ask_claude(claude_prompt, model="claude-opus"),
                            timeout=90.0
                        )

                        if claude_res.get("status") == "error":
                            error_msg = claude_res.get("error", "")
                            if "429" in error_msg or "quota" in error_msg.lower():
                                logger.warning("[DAEMON] Quota limit reached in Claude. Sleeping for 5 hours.")
                                await self._sleep(18000.0)
                            continue

                        claude_text = claude_res.get("text", "")
                        if not claude_text:
                            continue

                        # 4. Telegram messaging
                        if self.chat_id:
                            try:
                                await self.bot.send_photo(chat_id=self.chat_id, photo=url)
                            except Exception as e:
                                logger.error(f"[DAEMON] Failed to send photo: {e}")

                            chunk_size = 4000
                            for i in range(0, len(claude_text), chunk_size):
                                chunk = claude_text[i:i + chunk_size]
                                try:
                                    await self.bot.send_message(
                                        chat_id=self.chat_id,
                                        text=chunk,
                                        parse_mode="Markdown"
                                    )
                                except Exception:
                                    # Fallback without parse_mode if Markdown parsing fails
                                    try:
                                        await self.bot.send_message(
                                            chat_id=self.chat_id,
                                            text=chunk
                                        )
                                    except Exception as e2:
                                        logger.error(f"[DAEMON] Failed to send message chunk: {e2}")

                    except TimeoutError:
                        logger.error("[DAEMON] Timeout during AI processing.")
                        await self._sleep(60.0)
                    except Exception as e:
                        logger.error(f"[DAEMON] Error processing image {url}: {e}")
                        await self._sleep(60.0)

                    # Sleep between processing images
                    await self._sleep(10.0)

                # Pagination
                if "continue" in data:
                    continue_params = data["continue"]
                else:
                    logger.info("[DAEMON] Pagination ended. Restarting search.")
                    continue_params = {}
                    await self._sleep(1800.0)  # Wait 30 mins before full restart

            except Exception as e:
                logger.error(f"[DAEMON] Scraping error: {e}")
                await self._sleep(60.0)
