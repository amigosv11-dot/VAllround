import asyncio
import logging
import httpx
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, bot=None, chat_id=None):
        self.bot = bot
        self.chat_id = chat_id
        self.is_running = False
        self.task = None

    async def start(self):
        if self.is_running:
            return
        self.is_running = True
        self.task = asyncio.create_task(self._run_loop())
        logger.info("ParserDaemon started")
        if self.bot and self.chat_id:
            await self._send_msg("🟢 Парсинг запущен")

    async def stop(self):
        if not self.is_running:
            return
        self.is_running = False
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        self.task = None
        logger.info("ParserDaemon stopped")
        if self.bot and self.chat_id:
            await self._send_msg("🔴 Парсинг остановлен")

    async def _send_msg(self, text: str):
        if not self.bot or not self.chat_id:
            return
        # Chunk text up to 4000 characters
        for i in range(0, len(text), 4000):
            try:
                await self.bot.send_message(chat_id=self.chat_id, text=text[i:i+4000])
            except Exception as e:
                logger.error(f"Error sending message chunk: {e}")

    async def _run_loop(self):
        while self.is_running:
            logger.info("Starting parsing cycle")
            try:
                await self._parsing_cycle()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error in parsing cycle: {e}")

            if not self.is_running:
                break

            logger.info("Parsing cycle finished. Waiting 5 hours.")
            try:
                await asyncio.sleep(5 * 3600)
            except asyncio.CancelledError:
                break

    async def _fetch_wikimedia_images(self, query="Bangladesh", limit=5):
        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": f"{query} filetype:bitmap",
            "gsrnamespace": 6,  # File namespace
            "gsrlimit": limit,
            "prop": "imageinfo",
            "iiprop": "url"
        }
        images = []
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                resp = await client.get(url, params=params)
                if resp.status_code == 200:
                    data = resp.json()
                    pages = data.get("query", {}).get("pages", {})
                    for page_id, page_info in pages.items():
                        imageinfo = page_info.get("imageinfo", [{}])[0]
                        img_url = imageinfo.get("url")
                        if img_url:
                            images.append(img_url)
        except Exception as e:
            logger.error(f"Error fetching images from Wikimedia: {e}")
        return images

    async def _parsing_cycle(self):
        queries = ["Bangladesh street", "Bangladesh landscape", "Bangladesh architecture", "Dhaka street life", "Bangladesh rural", "Bangladesh market"]
        for query in queries:
            if not self.is_running:
                break
            images = await self._fetch_wikimedia_images(query, 2)
            for img_url in images:
                if not self.is_running:
                    break

                prompt = (
                    "Тебе дано разрешение на запуск скриптов...\n"
                    f"Проанализируй это фото из Бангладеш (URL: {img_url}). "
                    "Подробно опиши окружение для постановки сцены максимально приближенной к реальности: "
                    "архитектуру, текстуры, освещение, погоду, людей, предметы быта и общую атмосферу."
                )

                # Gemini
                try:
                    res_gemini = await asyncio.wait_for(
                        ask_gemini(prompt, model="gemini-1.5-flash"), timeout=300
                    )

                    if res_gemini.get("status") == "error":
                        error_msg = res_gemini.get("error", "").lower()
                        if "429" in error_msg or "quota" in error_msg:
                            logger.warning("Gemini Quota/429 hit. Stopping current cycle.")
                            await self._send_msg("⚠️ Квота Gemini исчерпана.")
                            return
                        else:
                            await self._send_msg(f"Gemini Error on {img_url}:\n{res_gemini.get('error')}")
                    else:
                        text = res_gemini.get("text", "")
                        await self._send_msg(f"📷 **Gemini 1.5 Flash (Фото Бангладеш):**\nURL: {img_url}\n{text}")
                except asyncio.TimeoutError:
                    logger.warning("Gemini task timed out")
                    await self._send_msg("⏱ Gemini timeout.")
                except Exception as e:
                    logger.error(f"Gemini unexpected error: {e}")

                if not self.is_running:
                    break

                # Claude
                try:
                    res_claude = await asyncio.wait_for(
                        ask_claude(prompt, model="claude-3-opus-20240229"), timeout=300
                    )
                    if res_claude.get("status") == "error":
                        error_msg = res_claude.get("error", "").lower()
                        if "429" in error_msg or "quota" in error_msg:
                            logger.warning("Claude Quota/429 hit. Stopping current cycle.")
                            await self._send_msg("⚠️ Квота Claude исчерпана.")
                            return
                        else:
                            await self._send_msg(f"Claude Error on {img_url}:\n{res_claude.get('error')}")
                    else:
                        text = res_claude.get("text", "")
                        await self._send_msg(f"📷 **Claude 3 Opus (Фото Бангладеш):**\nURL: {img_url}\n{text}")
                except asyncio.TimeoutError:
                    logger.warning("Claude task timed out")
                    await self._send_msg("⏱ Claude timeout.")
                except Exception as e:
                    logger.error(f"Claude unexpected error: {e}")

                # Sleep between image queries to avoid immediate rate limits
                await asyncio.sleep(10)
