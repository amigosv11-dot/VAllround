import asyncio
import logging
import httpx
import base64
from telegram import Bot
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, bot: Bot, chat_id: int):
        self.bot = bot
        self.chat_id = chat_id
        self._stop_event = asyncio.Event()
        self._task = None
        self.client = None

    async def start(self):
        self._stop_event.clear()
        if getattr(self, 'client', None) and not self.client.is_closed:
            await self.client.aclose()
        self.client = httpx.AsyncClient(timeout=30.0)

        self._task = asyncio.create_task(self._run())
        logger.info("[DAEMON] ParserDaemon started.")

    async def stop(self):
        self._stop_event.set()
        if self._task:
            # We don't cancel, we wait for it to finish gracefully
            await self._task
            self._task = None
        if getattr(self, 'client', None) and not self.client.is_closed:
            await self.client.aclose()
        logger.info("[DAEMON] ParserDaemon stopped.")

    async def _sleep_interruptible(self, duration: float):
        intervals = int(duration / 0.5)
        for _ in range(intervals):
            if self._stop_event.is_set():
                break
            await asyncio.sleep(0.5)

        # Remainder
        remainder = duration % 0.5
        if remainder > 0 and not self._stop_event.is_set():
            await asyncio.sleep(remainder)

    async def _handle_quota_sleep(self):
        logger.warning("[DAEMON] AI Quota exceeded or HTTP 429. Sleeping for 5 hours...")
        await self._sleep_interruptible(5 * 3600)

    async def _run(self):
        continue_params = {}
        seen_urls = set()

        try:
            while not self._stop_event.is_set():
                url = "https://commons.wikimedia.org/w/api.php"
                params = {
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": "Bangladesh",
                    "gsrnamespace": "6",  # 6 is for files
                    "prop": "imageinfo",
                    "iiprop": "url|mime",
                    "format": "json",
                }
                params.update(continue_params)

                headers = {
                    "User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"
                }

                try:
                    resp = await self.client.get(url, params=params, headers=headers)
                    resp.raise_for_status()
                    data = resp.json()
                except Exception as e:
                    logger.error(f"[DAEMON] API Error: {e}")
                    await self._sleep_interruptible(10.0)
                    continue

                if not data:
                    logger.warning("[DAEMON] Empty response from Wikimedia API.")
                    await self._sleep_interruptible(10.0)
                    continue

                pages = data.get("query", {}).get("pages", {})

                for page_id, page_info in pages.items():
                    if self._stop_event.is_set():
                        break

                    imageinfo = page_info.get("imageinfo", [])
                    if not imageinfo:
                        continue

                    img_url = imageinfo[0].get("url")
                    mime = imageinfo[0].get("mime")

                    if not img_url or img_url in seen_urls:
                        continue

                    seen_urls.add(img_url)

                    logger.info(f"[DAEMON] Processing new image: {img_url}")

                    try:
                        # 1. Download the image
                        img_resp = await self.client.get(img_url)
                        img_resp.raise_for_status()
                        b64_data = base64.b64encode(img_resp.content).decode("utf-8")
                        mime_type = mime or "image/jpeg"

                        # 2. Ask Gemini for raw description
                        gemini_prompt = "Опиши подробно окружение, объекты и освещение на этом фото для постановки сцены максимально приближенной к реальности. У тебя есть permission to run scripts to parse and surf."
                        gemini_payload = [
                            gemini_prompt,
                            {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                        ]

                        gemini_task = ask_gemini(gemini_payload, model="gemini-2.0-flash")
                        gemini_res = await asyncio.wait_for(gemini_task, timeout=30.0)

                        if gemini_res.get("status") == "error":
                            error_msg = gemini_res.get("error", "")
                            if "quota" in error_msg.lower() or "429" in error_msg:
                                await self._handle_quota_sleep()
                            continue

                        raw_description = gemini_res.get("text", "")
                        if not raw_description:
                            continue

                        # 3. Ask Claude Opus for structured report
                        claude_prompt = f"На основе следующего сырого описания фото из Бангладеш составь структурированный отчет для постановки реалистичной сцены. У тебя есть permission to run scripts to parse and surf.\n\nОписание:\n{raw_description}"
                        claude_task = ask_claude(claude_prompt, model="claude-opus")
                        claude_res = await asyncio.wait_for(claude_task, timeout=30.0)

                        if claude_res.get("status") == "error":
                            error_msg = claude_res.get("error", "")
                            if "quota" in error_msg.lower() or "429" in error_msg:
                                await self._handle_quota_sleep()
                            continue

                        final_report = claude_res.get("text", "")
                        if not final_report:
                            continue

                        # 4. Send to Telegram
                        if self.bot and self.chat_id:
                            try:
                                await self.bot.send_photo(chat_id=self.chat_id, photo=img_resp.content)
                            except Exception as e:
                                logger.error(f"[DAEMON] Error sending photo: {e}")

                            try:
                                await self.bot.send_message(chat_id=self.chat_id, text=final_report, parse_mode="Markdown")
                            except Exception as e:
                                logger.warning(f"[DAEMON] Error sending Markdown message, falling back to plain text: {e}")
                                try:
                                    await self.bot.send_message(chat_id=self.chat_id, text=final_report)
                                except Exception as inner_e:
                                    logger.error(f"[DAEMON] Error sending plain text message: {inner_e}")

                        logger.info(f"[DAEMON] Successfully processed and generated report for {img_url}")

                    except asyncio.TimeoutError:
                        logger.error(f"[DAEMON] Timeout processing image {img_url}. Recovering...")
                    except Exception as e:
                        logger.error(f"[DAEMON] Error processing image {img_url}: {e}")

                    await self._sleep_interruptible(5.0)  # Wait between processings

                if self._stop_event.is_set():
                    break

                if "continue" in data:
                    continue_params = data["continue"]
                else:
                    logger.info("[DAEMON] Reached end of pagination. Resetting and sleeping.")
                    continue_params = {}
                    await self._sleep_interruptible(60.0)

        except Exception as e:
            logger.error(f"[DAEMON] Unexpected error: {e}")
        finally:
            logger.info("[DAEMON] Daemon loop exited.")
