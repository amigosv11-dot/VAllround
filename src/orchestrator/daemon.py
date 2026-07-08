import asyncio
import logging
import httpx
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, bot, chat_id: int):
        self.bot = bot
        self.chat_id = chat_id
        self.is_running = False
        self._stop_event = asyncio.Event()
        self.task = None
        self.seen_urls = set()
        self.client = None

    async def _interruptible_sleep(self, duration: float):
        """Interruptible sleep to allow graceful shutdown."""
        interval = 0.5
        waited = 0.0
        while waited < duration and not self._stop_event.is_set():
            await asyncio.sleep(interval)
            waited += interval

    async def start(self):
        if self.is_running:
            return
        self.is_running = True
        self._stop_event.clear()
        self.client = httpx.AsyncClient(timeout=30.0)
        self.task = asyncio.create_task(self.run_loop())
        logger.info("[DAEMON] ParserDaemon started")
        if self.chat_id:
            await self.bot.send_message(chat_id=self.chat_id, text="🟢 Демон запущен")

    async def stop(self):
        if not self.is_running:
            return
        self.is_running = False
        self._stop_event.set()
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        if self.client:
            await self.client.aclose()
        logger.info("[DAEMON] ParserDaemon stopped")
        if self.chat_id:
            await self.bot.send_message(chat_id=self.chat_id, text="🔴 Демон остановлен")

    async def run_loop(self):
        continue_params = {}
        wiki_url = "https://commons.wikimedia.org/w/api.php"
        headers = {'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'}

        while not self._stop_event.is_set():
            try:
                params = {
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrsearch": "filetype:bitmap",
                    "gsrnamespace": "6",
                    "gsrlimit": "5",
                    "prop": "imageinfo",
                    "iiprop": "url|mime",
                }
                params.update(continue_params)

                response = await self.client.get(wiki_url, params=params, headers=headers, timeout=30.0)

                if response.status_code == 429:
                    logger.warning("[DAEMON] Rate limit hit. Sleeping for 5 hours.")
                    if self.chat_id:
                        await self.bot.send_message(chat_id=self.chat_id, text="💤 Квота исчерпана, засыпаю на 5 часов...")
                    await self._interruptible_sleep(5 * 3600)
                    continue

                response.raise_for_status()
                data = response.json()
                if not data:
                    logger.warning("[DAEMON] Empty response from Wikipedia API")
                    await self._interruptible_sleep(60)
                    continue

                if "continue" in data:
                    continue_params = data["continue"]
                else:
                    continue_params = {}
                    await self._interruptible_sleep(300)

                pages = data.get("query", {}).get("pages", {})

                for page_id, page_info in pages.items():
                    if self._stop_event.is_set():
                        break

                    image_info = page_info.get("imageinfo", [])
                    if not image_info:
                        continue

                    image_url = image_info[0].get("url")
                    mime = image_info[0].get("mime")

                    if not image_url or image_url in self.seen_urls:
                        continue

                    self.seen_urls.add(image_url)

                    await self._process_image(image_url, mime)

                await self._interruptible_sleep(10)

            except Exception as e:
                logger.error(f"[DAEMON] Error in run_loop: {e}")
                if "quota" in str(e).lower() or "429" in str(e):
                    if self.chat_id:
                        try:
                            await self.bot.send_message(chat_id=self.chat_id, text="💤 Ошибка квоты, засыпаю на 5 часов...")
                        except:
                            pass
                    await self._interruptible_sleep(5 * 3600)
                else:
                    await self._interruptible_sleep(60)

    async def _process_image(self, url: str, mime: str):
        try:
            logger.info(f"[DAEMON] Processing image: {url}")

            # Download image
            response = await self.client.get(url, timeout=30.0)
            response.raise_for_status()
            image_bytes = response.content

            gemini_prompt = "Опиши подробно, что изображено на этой картинке. Обрати внимание на детали, цвета, объекты и контекст."

            try:
                gemini_res = await asyncio.wait_for(
                    ask_gemini(question=gemini_prompt, model="gemini-2.0-flash", image_bytes=image_bytes, mime_type=mime),
                    timeout=60.0
                )
            except asyncio.TimeoutError:
                raise Exception("Gemini timeout")

            if gemini_res.get("status") != "ok":
                raise Exception(f"Gemini error: {gemini_res.get('error')}")

            raw_description = gemini_res.get("text", "")
            if not raw_description:
                return

            claude_prompt = f"Ты опытный аналитик. Я даю тебе сырое описание картинки от другой модели. Сделай из этого красивый, структурированный отчет на русском языке. Сырое описание: {raw_description}"

            try:
                claude_res = await asyncio.wait_for(
                    ask_claude(question=claude_prompt, model="claude-opus"),
                    timeout=60.0
                )
            except asyncio.TimeoutError:
                raise Exception("Claude timeout")

            if claude_res.get("status") != "ok":
                raise Exception(f"Claude error: {claude_res.get('error')}")

            final_report = claude_res.get("text", "")
            if not final_report:
                return

            if self.chat_id:
                try:
                    await self.bot.send_photo(chat_id=self.chat_id, photo=url)
                except Exception as e:
                    logger.error(f"[DAEMON] Failed to send photo: {e}")

                # Chunk message
                max_len = 4000
                chunks = [final_report[i:i+max_len] for i in range(0, len(final_report), max_len)]
                for chunk in chunks:
                    try:
                        await self.bot.send_message(chat_id=self.chat_id, text=chunk, parse_mode="Markdown")
                    except Exception:
                        await self.bot.send_message(chat_id=self.chat_id, text=chunk)

        except Exception as e:
            logger.error(f"[DAEMON] Error processing image {url}: {e}")
            if "quota" in str(e).lower() or "429" in str(e) or "exhausted" in str(e).lower():
                raise e # re-raise to trigger 5 hour sleep in run_loop
