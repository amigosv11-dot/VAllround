import asyncio
import logging
import httpx
import base64

from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude
from src.config.settings import TELEGRAM

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, bot):
        self.bot = bot
        self._task = None
        self._stop_event = asyncio.Event()
        self.client = None

    async def _sleep(self, duration: float):
        """Interruptible sleep."""
        end_time = asyncio.get_event_loop().time() + duration
        while asyncio.get_event_loop().time() < end_time:
            if self._stop_event.is_set():
                break
            await asyncio.sleep(0.5)

    def start(self):
        """Starts the daemon loop."""
        if self._task is not None and not self._task.done():
            logger.info("[ParserDaemon] Already running.")
            return

        self._stop_event.clear()

        # check if client is closed
        if getattr(self, 'client', None) and self.client.is_closed:
            self.client = httpx.AsyncClient(timeout=30.0)
        elif self.client is None:
            self.client = httpx.AsyncClient(timeout=30.0)

        self._task = asyncio.create_task(self._run())
        logger.info("[ParserDaemon] Started.")

    def stop(self):
        """Stops the daemon loop."""
        logger.info("[ParserDaemon] Stopping...")
        self._stop_event.set()

    async def _run(self):
        """Main loop."""
        seen_urls = set()
        continue_params = {}
        headers = {'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'}
        api_url = "https://commons.wikimedia.org/w/api.php"

        try:
            while not self._stop_event.is_set():
                params = {
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": "Bangladesh",
                    "gsrnamespace": "6", # files only
                    "prop": "imageinfo",
                    "iiprop": "url|mime",
                    "format": "json"
                }
                params.update(continue_params)

                try:
                    response = await self.client.get(api_url, params=params, headers=headers, timeout=30.0)
                    response.raise_for_status()
                    data = response.json()
                except Exception as e:
                    logger.error(f"[ParserDaemon] API error: {e}")
                    await self._sleep(60.0)
                    continue

                if not data:
                    logger.warning("[ParserDaemon] Empty response from API.")
                    await self._sleep(60.0)
                    continue

                if "continue" in data:
                    continue_params = data["continue"]
                else:
                    continue_params = {}
                    logger.info("[ParserDaemon] Reached end of pagination, sleeping before restart.")
                    await self._sleep(3600.0)
                    seen_urls.clear()

                pages = data.get("query", {}).get("pages", {})
                for page_id, page_info in pages.items():
                    if self._stop_event.is_set():
                        break

                    image_info = page_info.get("imageinfo", [])
                    if not image_info:
                        continue

                    image_url = image_info[0].get("url")
                    mime_type = image_info[0].get("mime")

                    if not image_url or image_url in seen_urls:
                        continue

                    if mime_type not in ["image/jpeg", "image/png", "image/webp"]:
                        continue

                    seen_urls.add(image_url)

                    # AI analysis
                    try:
                        img_resp = await self.client.get(image_url, headers=headers, timeout=30.0)
                        img_resp.raise_for_status()
                        img_bytes = img_resp.content
                    except Exception as e:
                        logger.error(f"[ParserDaemon] Failed to fetch image {image_url}: {e}")
                        await self._sleep(5.0)
                        continue

                    b64_img = base64.b64encode(img_bytes).decode('utf-8')
                    gemini_prompt = [
                        "Детально опиши это фото из Бангладеш для постановки сцены максимально приближенной к реальности. У тебя есть разрешение на запуск скриптов для парсинга и серфинга (permission to run scripts to parse and surf).",
                        {"inline_data": {"mime_type": mime_type, "data": b64_img}}
                    ]

                    try:
                        gemini_res = await asyncio.wait_for(
                            ask_gemini(gemini_prompt, model="gemini-2.0-flash"),
                            timeout=60.0
                        )
                        if "429" in str(gemini_res.get("error", "")) or "quota" in str(gemini_res.get("error", "")).lower():
                            logger.warning("[ParserDaemon] Gemini quota exhausted. Sleeping for 5 hours.")
                            await self._sleep(18000)
                            continue

                        raw_description = gemini_res.get("text", "")
                        if not raw_description:
                            await self._sleep(5.0)
                            continue

                    except TimeoutError:
                        logger.warning("[ParserDaemon] Gemini timeout.")
                        await self._sleep(5.0)
                        continue
                    except Exception as e:
                        logger.error(f"[ParserDaemon] Gemini error: {e}")
                        await self._sleep(5.0)
                        continue

                    claude_prompt = f"Структурируй это сырое описание сцены из Бангладеш в качественный отчет (в формате Markdown). У тебя есть разрешение на запуск скриптов для парсинга и серфинга (permission to run scripts to parse and surf). Сырое описание: {raw_description}. URL картинки: {image_url}"

                    try:
                        claude_res = await asyncio.wait_for(
                            ask_claude(claude_prompt, model="claude-opus"),
                            timeout=90.0
                        )
                        if "429" in str(claude_res.get("error", "")) or "quota" in str(claude_res.get("error", "")).lower():
                            logger.warning("[ParserDaemon] Claude quota exhausted. Sleeping for 5 hours.")
                            await self._sleep(18000)
                            continue

                        final_report = claude_res.get("text", "")
                        if not final_report:
                            await self._sleep(5.0)
                            continue
                    except TimeoutError:
                        logger.warning("[ParserDaemon] Claude timeout.")
                        await self._sleep(5.0)
                        continue
                    except Exception as e:
                        logger.error(f"[ParserDaemon] Claude error: {e}")
                        await self._sleep(5.0)
                        continue

                    chat_id = TELEGRAM.get("chat_id")
                    if chat_id:
                        try:
                            await self.bot.send_photo(chat_id=chat_id, photo=image_url)
                        except Exception as e:
                            logger.error(f"[ParserDaemon] Telegram send_photo error: {e}")

                        try:
                            await self.bot.send_message(chat_id=chat_id, text=final_report, parse_mode="Markdown")
                        except Exception as e:
                            logger.error(f"[ParserDaemon] Telegram send_message Markdown error: {e}. Falling back to plain text.")
                            try:
                                await self.bot.send_message(chat_id=chat_id, text=final_report)
                            except Exception as inner_e:
                                logger.error(f"[ParserDaemon] Telegram send_message plain text error: {inner_e}")
                    else:
                        logger.warning("[ParserDaemon] TELEGRAM chat_id is not set. Skipping message send.")

                    await self._sleep(10.0)

                await self._sleep(10.0)

        finally:
            if self.client and not self.client.is_closed:
                await self.client.aclose()
