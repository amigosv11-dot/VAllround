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
        self._stop_event = asyncio.Event()
        self._task = None
        self.client = None
        self.chat_id = TELEGRAM.get("chat_id")
        self.seen_urls = set()

    async def _interruptible_sleep(self, duration: float):
        """Сон с прерыванием."""
        end_time = asyncio.get_event_loop().time() + duration
        while asyncio.get_event_loop().time() < end_time:
            if self._stop_event.is_set():
                break
            await asyncio.sleep(0.5)

    async def start(self):
        if self._task and not self._task.done():
            logger.warning("ParserDaemon уже запущен")
            return

        self._stop_event.clear()

        if not getattr(self, 'client', None) or self.client.is_closed:
            self.client = httpx.AsyncClient(timeout=30.0)

        self._task = asyncio.create_task(self._run())
        logger.info("ParserDaemon запущен")
        if self.chat_id:
            await self.bot.send_message(chat_id=self.chat_id, text="🟢 Парсер Бангладеш запущен!")

    async def stop(self):
        if not self._task or self._task.done():
            return

        self._stop_event.set()
        await self._task

        if getattr(self, 'client', None) and not self.client.is_closed:
            await self.client.aclose()

        logger.info("ParserDaemon остановлен")
        if self.chat_id:
            await self.bot.send_message(chat_id=self.chat_id, text="🔴 Парсер Бангладеш остановлен!")

    async def _run(self):
        continue_params = {}
        headers = {'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'}
        try:
            while not self._stop_event.is_set():
                url = "https://commons.wikimedia.org/w/api.php"
                params = {
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrsearch": "Bangladesh street",
                    "gsrnamespace": "6",
                    "gsrlimit": "10",
                    "prop": "imageinfo",
                    "iiprop": "url"
                }
                params.update(continue_params)

                try:
                    response = await self.client.get(url, params=params, headers=headers, timeout=30.0)
                    response.raise_for_status()
                    data = response.json()

                    if not data:
                        logger.warning("Empty response from Wikimedia API.")
                        await self._interruptible_sleep(60.0)
                        continue

                    pages = data.get("query", {}).get("pages", {})

                    for page_id, page_data in pages.items():
                        if self._stop_event.is_set():
                            break

                        image_info = page_data.get("imageinfo", [])
                        if not image_info:
                            continue

                        image_url = image_info[0].get("url")
                        if not image_url or image_url in self.seen_urls:
                            continue

                        self.seen_urls.add(image_url)
                        logger.info(f"Found image: {image_url}")

                        # AI integration step will go here
                        try:
                            # 1. Download image
                            img_resp = await self.client.get(image_url, timeout=30.0)
                            img_resp.raise_for_status()

                            # Determine mime type from extension
                            mime_type = "image/jpeg"
                            if image_url.lower().endswith(".png"):
                                mime_type = "image/png"
                            elif image_url.lower().endswith(".webp"):
                                mime_type = "image/webp"

                            b64_data = base64.b64encode(img_resp.content).decode("utf-8")

                            # 2. Ask Gemini for raw description
                            gemini_prompt = "Опиши подробно это фото из Бангладеш. Обрати внимание на окружение для постановки сцены максимально приближенной к реальности. У тебя есть разрешение на выполнение скриптов для парсинга и серфинга."
                            gemini_payload = [
                                gemini_prompt,
                                {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                            ]
                            gemini_task = asyncio.wait_for(ask_gemini(gemini_payload, model="gemini-2.0-flash"), timeout=60.0)
                            gemini_result = await gemini_task

                            if gemini_result.get("status") != "ok":
                                logger.error(f"Gemini error: {gemini_result.get('error')}")
                                continue

                            raw_desc = gemini_result.get("text", "")

                            # 3. Ask Claude for structured report
                            claude_prompt = f"На основе сырого описания фото из Бангладеш составь качественный, структурированный отчет об окружении для постановки реалистичной сцены. Включи URL исходного фото: {image_url}. Сырое описание: {raw_desc}. У тебя есть разрешение на выполнение скриптов для парсинга и серфинга."
                            claude_task = asyncio.wait_for(ask_claude(claude_prompt, model="claude-opus"), timeout=60.0)
                            claude_result = await claude_task

                            if claude_result.get("status") != "ok":
                                logger.error(f"Claude error: {claude_result.get('error')}")
                                continue

                            final_report = claude_result.get("text", "")

                            # 4. Send to Telegram
                            if self.chat_id:
                                try:
                                    await self.bot.send_photo(chat_id=self.chat_id, photo=image_url)
                                except Exception as e:
                                    logger.error(f"Error sending photo: {e}")

                                try:
                                    await self.bot.send_message(chat_id=self.chat_id, text=final_report, parse_mode="Markdown")
                                except Exception:
                                    # Fallback to plain text if Markdown fails
                                    await self.bot.send_message(chat_id=self.chat_id, text=final_report)

                        except TimeoutError:
                            logger.error("AI request timed out, restarting cycle.")
                            await self._interruptible_sleep(10.0)
                            continue
                        except Exception as e:
                            logger.error(f"Error in AI/Messaging pipeline: {e}")

                        await self._interruptible_sleep(5.0)

                    if "continue" in data:
                        continue_params = data["continue"]
                    else:
                        continue_params = {}
                        await self._interruptible_sleep(300.0) # sleep 5 min before restarting

                except httpx.HTTPStatusError as e:
                    if e.response.status_code == 429:
                        logger.warning("Quota exhausted, sleeping for 5 hours")
                        await self._interruptible_sleep(18000.0) # 5 hours
                    else:
                        logger.error(f"HTTP error: {e}")
                        await self._interruptible_sleep(60.0)
                except Exception as e:
                    logger.error(f"Error fetching API: {e}")
                    await self._interruptible_sleep(60.0)

        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error(f"Ошибка в ParserDaemon: {e}")