import asyncio
import logging
import httpx

from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini, process_pdf_from_url

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, bot, chat_id: int):
        self.bot = bot
        self.chat_id = chat_id
        self.is_running = False
        self._task: asyncio.Task = None
        self.loop_interval = 5 * 60 * 60  # 5 hours in seconds
        self.gsroffset = 0

    def start(self):
        if self.is_running:
            return
        self.is_running = True
        self._task = asyncio.create_task(self._run_loop())
        logger.info("ParserDaemon started")

    def stop(self):
        if not self.is_running:
            return
        self.is_running = False
        if self._task:
            self._task.cancel()
        logger.info("ParserDaemon stopped")

    async def _run_loop(self):
        while self.is_running:
            try:
                await self._process_cycle()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error in ParserDaemon loop: {e}")

            if self.is_running:
                await asyncio.sleep(self.loop_interval)

    async def _fetch_wikimedia_images(self, query="Bangladesh", limit=5):
        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "format": "json",
            "prop": "imageinfo",
            "generator": "search",
            "gsrsearch": f"filetype:bitmap {query}",
            "gsrlimit": limit,
            "gsroffset": self.gsroffset,
            "iiprop": "url",
        }
        images = []
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.get(url, params=params)
                resp.raise_for_status()
                data = resp.json()

                # Update offset for next time
                if "continue" in data and "gsroffset" in data["continue"]:
                    self.gsroffset = data["continue"]["gsroffset"]
                else:
                    self.gsroffset += limit

                pages = data.get("query", {}).get("pages", {})
                for page_id, page in pages.items():
                    if "imageinfo" in page and len(page["imageinfo"]) > 0:
                        image_url = page["imageinfo"][0].get("url")
                        if image_url:
                            images.append(image_url)
        except Exception as e:
            logger.error(f"Failed to fetch images from Wikimedia Commons: {e}")

        return images

    async def _send_to_telegram(self, text: str):
        if not text:
            return

        # Telegram max message size is 4096. We chunk to 4000 to be safe.
        chunk_size = 4000
        for i in range(0, len(text), chunk_size):
            chunk = text[i:i + chunk_size]
            try:
                await self.bot.send_message(
                    chat_id=self.chat_id,
                    text=chunk,
                    disable_web_page_preview=True
                )
            except Exception as e:
                logger.error(f"Failed to send chunk to Telegram: {e}")

    async def _process_cycle(self):
        images = await self._fetch_wikimedia_images()
        if not images:
            logger.info("No images found in this cycle.")
            return

        prompt = (
            "Тебе дано разрешение на запуск скриптов. Опиши детально сцену и окружение в Бангладеш, "
            "показанную на фото, для создания реалистичного рендера с разных ракурсов."
        )

        for img_url in images:
            if not self.is_running:
                break

            try:
                # 1. Claude Task
                claude_task = ask_claude(
                    question=f"{prompt}\nURL: {img_url}",
                    model="claude-3-opus-20240229"
                )
                claude_res = await asyncio.wait_for(claude_task, timeout=300)

                # Check for quota errors
                if "quota" in str(claude_res.get("error", "")).lower() or "429" in str(claude_res.get("error", "")):
                    logger.warning("Claude quota exhausted, stopping daemon.")
                    await self._send_to_telegram("⚠️ Claude quota exhausted, stopping parsing daemon.")
                    self.stop()
                    break

                claude_text = claude_res.get("text", "")
                if claude_text:
                    await self._send_to_telegram(f"📷 **Claude Image Parse:**\nURL: {img_url}\n\n{claude_text}")

                # 2. Gemini Task (Vision)
                # We use process_pdf_from_url as it uses the file_uri with Gemini, works for images too in gemini-2.0-flash
                gemini_task = process_pdf_from_url(
                    pdf_url=img_url,
                    prompt=prompt
                )
                gemini_res = await asyncio.wait_for(gemini_task, timeout=300)

                if "quota" in str(gemini_res.get("error", "")).lower() or "429" in str(gemini_res.get("error", "")):
                    logger.warning("Gemini quota exhausted, stopping daemon.")
                    await self._send_to_telegram("⚠️ Gemini quota exhausted, stopping parsing daemon.")
                    self.stop()
                    break

                gemini_text = gemini_res.get("text", "")
                if gemini_text:
                    await self._send_to_telegram(f"📷 **Gemini Image Parse:**\nURL: {img_url}\n\n{gemini_text}")

            except asyncio.TimeoutError:
                logger.error(f"Timeout processing image {img_url}")
            except Exception as e:
                logger.error(f"Error processing image {img_url}: {e}")

            # Optional small delay between images to avoid rapid API hits
            await asyncio.sleep(5)
