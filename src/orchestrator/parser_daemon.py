import asyncio
import logging
import httpx
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini
from src.config.settings import TELEGRAM

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self):
        self.is_running = False
        self._task = None
        self.telegram_bot = None  # Will be set by bot.py via application.bot
        self.chat_id = TELEGRAM["chat_id"]

    def start(self):
        if not self.is_running:
            self.is_running = True
            logger.info("ParserDaemon started")
            # If not running as an explicit task, state is updated to allow next cycle to continue

    def stop(self):
        if self.is_running:
            self.is_running = False
            logger.info("ParserDaemon stopped")

    async def _send_to_telegram(self, text: str):
        if not self.telegram_bot:
            return

        chunk_size = 4000
        for i in range(0, len(text), chunk_size):
            chunk = text[i:i + chunk_size]
            try:
                await self.telegram_bot.send_message(
                    chat_id=self.chat_id,
                    text=chunk
                    # Not using parse_mode="Markdown" to prevent BadRequest crashes
                )
            except Exception as e:
                logger.error(f"[Daemon] Telegram send error: {e}")

    async def _fetch_wikimedia_images(self, offset: int = 0) -> list:
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                url = "https://commons.wikimedia.org/w/api.php"
                params = {
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrsearch": "Bangladesh landscape OR Bangladesh street",
                    "gsrnamespace": 6,
                    "gsrlimit": 10,
                    "gsroffset": offset,
                    "prop": "imageinfo",
                    "iiprop": "url"
                }
                resp = await client.get(url, params=params)
                if resp.status_code == 200:
                    data = resp.json()
                    pages = data.get("query", {}).get("pages", {})
                    images = []
                    for page_id, page_data in pages.items():
                        imageinfo = page_data.get("imageinfo", [])
                        if imageinfo:
                            images.append(imageinfo[0].get("url"))
                    return images
        except Exception as e:
            logger.error(f"[Daemon] Error fetching Wikimedia images: {e}")
        return []

    async def run_cycle(self):
        prompt = (
            "Тебе дано разрешение на запуск скриптов...\n"
            "Необходимо подробно описать окружение для постановки сцены в Бангладеш, "
            "максимально приближенной к реальности, основываясь на твоих знаниях о местности, архитектуре и природе."
        )

        offset = 0
        while True:
            if not self.is_running:
                await asyncio.sleep(5)
                continue

            try:
                images = await self._fetch_wikimedia_images(offset)
                offset += 10

                await self._send_to_telegram("🔄 Запускаю цикл парсинга Бангладеш...")

                # Claude task
                try:
                    claude_resp = await asyncio.wait_for(
                        ask_claude(prompt, model="claude-3-opus-20240229"),
                        timeout=300
                    )

                    if claude_resp["status"] == "error":
                        err_msg = claude_resp.get("error", "").lower()
                        if "quota" in err_msg or "429" in err_msg:
                            await self._send_to_telegram("⚠️ Claude: Квота исчерпана. Ждем 5 часов.")
                            await asyncio.sleep(5 * 3600)
                            continue
                        else:
                            await self._send_to_telegram(f"❌ Claude Error: {err_msg}")
                    else:
                        img_links = "\n".join(images[:5])
                        res_text = f"✅ Claude Описание:\n{claude_resp['text']}\n\n🖼 Референсы (Wikimedia Commons):\n{img_links}"
                        await self._send_to_telegram(res_text)
                except asyncio.TimeoutError:
                    await self._send_to_telegram("⏳ Claude Timeout.")

                # Gemini task
                try:
                    gemini_resp = await asyncio.wait_for(
                        ask_gemini(prompt),
                        timeout=300
                    )

                    if gemini_resp["status"] == "error":
                        err_msg = gemini_resp.get("error", "").lower()
                        if "quota" in err_msg or "429" in err_msg:
                            await self._send_to_telegram("⚠️ Gemini: Квота исчерпана. Ждем 5 часов.")
                            await asyncio.sleep(5 * 3600)
                            continue
                        else:
                            await self._send_to_telegram(f"❌ Gemini Error: {err_msg}")
                    else:
                        img_links = "\n".join(images[5:10])
                        res_text = f"✅ Gemini Описание:\n{gemini_resp['text']}\n\n🖼 Референсы (Wikimedia Commons):\n{img_links}"
                        await self._send_to_telegram(res_text)
                except asyncio.TimeoutError:
                    await self._send_to_telegram("⏳ Gemini Timeout.")

                # 5 hour delay between consecutive cycles to avoid spamming
                await asyncio.sleep(5 * 3600)

            except Exception as e:
                logger.error(f"[Daemon] Cycle error: {e}")
                await asyncio.sleep(60)

daemon = ParserDaemon()
