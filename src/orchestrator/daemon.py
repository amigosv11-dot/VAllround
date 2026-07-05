import asyncio
import logging
import httpx
import base64
from telegram import Bot
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude
from src.config.settings import TELEGRAM

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, bot: Bot):
        self.bot = bot
        self._stop_event = asyncio.Event()
        self._task = None
        self.client = None

    async def _interruptible_sleep(self, duration: float):
        """Сон, который можно прервать через stop()."""
        slept = 0.0
        step = 0.5
        while slept < duration:
            if self._stop_event.is_set():
                break
            await asyncio.sleep(step)
            slept += step

    async def start(self):
        if self._task and not self._task.done():
            logger.warning("[Daemon] Уже запущен!")
            return
        logger.info("[Daemon] Запуск...")
        self._stop_event.clear()
        self.client = httpx.AsyncClient()
        self._task = asyncio.create_task(self._loop())

    async def stop(self):
        logger.info("[Daemon] Остановка...")
        self._stop_event.set()
        if self._task:
            await self._task
            self._task = None
        if self.client:
            await self.client.aclose()
            self.client = None
        logger.info("[Daemon] Остановлен.")

    async def _loop(self):
        continue_params = {}
        seen_urls = set()

        while not self._stop_event.is_set():
            params = {
                "action": "query",
                "format": "json",
                "generator": "search",
                "gsrsearch": "Bangladesh",
                "gsrnamespace": "6",
                "gsrlimit": "10",
                "prop": "imageinfo",
                "iiprop": "url|mime",
            }
            params.update(continue_params)

            try:
                response = await self.client.get(
                    "https://commons.wikimedia.org/w/api.php",
                    params=params,
                    headers={"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"},
                    timeout=30.0
                )
                response.raise_for_status()
                data = response.json()
            except Exception as e:
                logger.error(f"[Daemon] Ошибка API: {e}")
                await self._interruptible_sleep(10.0)
                continue

            if not data or "query" not in data or "pages" not in data:
                logger.warning("[Daemon] Конец результатов или пустой ответ, начинаем заново...")
                continue_params = {}
                await self._interruptible_sleep(60.0)
                continue

            pages = data["query"]["pages"]
            for page_id, page_info in pages.items():
                if self._stop_event.is_set():
                    break
                if "imageinfo" not in page_info or not page_info["imageinfo"]:
                    continue

                image_url = page_info["imageinfo"][0].get("url")
                if not image_url or image_url in seen_urls:
                    continue
                seen_urls.add(image_url)

                try:
                    # Download image
                    img_response = await self.client.get(image_url, timeout=30.0)
                    img_response.raise_for_status()
                    image_bytes = img_response.content

                    # Determine MIME
                    mime_type = "image/jpeg"
                    if image_url.lower().endswith(".png"):
                        mime_type = "image/png"
                    elif image_url.lower().endswith(".webp"):
                        mime_type = "image/webp"

                    b64_data = base64.b64encode(image_bytes).decode("utf-8")

                    # Gemini Vision
                    gemini_prompt = "Опиши подробно, что изображено на фото (окружение, объекты, ракурсы, освещение, люди, транспорт). Разрешаю запускать скрипты парсинга и серфинга."
                    gemini_payload = [
                        gemini_prompt,
                        {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                    ]

                    try:
                        gemini_resp = await asyncio.wait_for(
                            ask_gemini(gemini_payload, model="gemini-2.0-flash"), timeout=60.0
                        )
                    except TimeoutError:
                        logger.error("[Daemon] Gemini timeout, restarting cycle.")
                        continue

                    if "quota" in gemini_resp.get("error", "").lower() or "429" in gemini_resp.get("error", ""):
                        logger.warning("[Daemon] Quota exhausted! Sleeping 5 hours...")
                        await self._interruptible_sleep(5 * 3600)
                        continue

                    raw_desc = gemini_resp.get("text", "")
                    if not raw_desc:
                        continue

                    # Claude Report
                    claude_prompt = f"Сделай структурированный отчет для постановки сцены из Бангладеш на основе этого описания: {raw_desc}. URL: {image_url}. Разрешаю запускать скрипты парсинга и серфинга."

                    try:
                        claude_resp = await asyncio.wait_for(
                            ask_claude(claude_prompt, model="claude-opus"), timeout=60.0
                        )
                    except TimeoutError:
                        logger.error("[Daemon] Claude timeout, restarting cycle.")
                        continue

                    if "quota" in claude_resp.get("error", "").lower() or "429" in claude_resp.get("error", ""):
                        logger.warning("[Daemon] Quota exhausted! Sleeping 5 hours...")
                        await self._interruptible_sleep(5 * 3600)
                        continue

                    report_text = claude_resp.get("text", "")
                    if not report_text:
                        continue

                    chat_id = TELEGRAM.get("chat_id")
                    if chat_id:
                        try:
                            await self.bot.send_photo(chat_id=chat_id, photo=image_url)
                        except Exception as e:
                            logger.error(f"[Daemon] Ошибка отправки фото {image_url}: {e}")

                        chunk_size = 4000
                        for i in range(0, len(report_text), chunk_size):
                            chunk = report_text[i:i+chunk_size]
                            try:
                                await self.bot.send_message(chat_id=chat_id, text=chunk, parse_mode="Markdown")
                            except Exception as e:
                                logger.warning(f"[Daemon] Ошибка Markdown парсинга, пробуем как plain text: {e}")
                                try:
                                    await self.bot.send_message(chat_id=chat_id, text=chunk)
                                except Exception as e2:
                                    logger.error(f"[Daemon] Ошибка отправки текста: {e2}")

                    await self._interruptible_sleep(10.0)

                except Exception as e:
                    logger.error(f"[Daemon] Ошибка анализа {image_url}: {e}")
                    continue

            if "continue" in data:
                continue_params = data["continue"]
            else:
                logger.info("[Daemon] Достигнут конец пагинации, сброс.")
                continue_params = {}
                await self._interruptible_sleep(60.0)
