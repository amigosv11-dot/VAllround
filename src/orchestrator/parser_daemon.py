import asyncio
import logging
import httpx
import random
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self):
        self.is_running = False
        self._task = None
        self.interval_seconds = 5 * 3600  # 5 hours
        self.claude_model = "claude-3-opus-20240229"
        self.gemini_model = "gemini-1.5-flash"
        self.prompts = [
            "Парсинг последних новостей в области искусственного интеллекта.",
            "Сбор данных о новых тенденциях в веб-разработке.",
            "Анализ последних публикаций по машинному обучению.",
            "Серфинг новых статей на тему кибербезопасности."
        ]

    async def fetch_wikimedia_image(self, query: str) -> str:
        """Fetch image from Wikimedia Commons using httpx to supplement text."""
        url = "https://en.wikipedia.org/w/api.php"
        params = {
            "action": "query",
            "format": "json",
            "prop": "pageimages",
            "generator": "search",
            "gsrsearch": query,
            "gsrlimit": 1,
            "pithumbsize": 500
        }
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(url, params=params)
                if resp.status_code == 200:
                    data = resp.json()
                    pages = data.get("query", {}).get("pages", {})
                    for page_id, page_data in pages.items():
                        if "thumbnail" in page_data:
                            return page_data["thumbnail"]["source"]
        except Exception as e:
            logger.warning(f"Error fetching wikimedia image: {e}")
        return ""

    def start(self):
        if not self.is_running:
            self.is_running = True
            self._task = asyncio.create_task(self.run())
            logger.info("ParserDaemon started.")

    def stop(self):
        self.is_running = False
        if self._task:
            self._task.cancel()
            self._task = None
        logger.info("ParserDaemon stopped.")

    async def _run_task_with_retry(self, coro_func, *args, **kwargs):
        while self.is_running:
            try:
                return await asyncio.wait_for(coro_func(*args, **kwargs), timeout=300)
            except asyncio.TimeoutError:
                logger.warning(f"Task hanging, timed out after 300s. Restarting query...")
                continue
            except Exception as e:
                logger.error(f"Query error: {e}")
                return {"status": "error", "error": str(e)}
        return {"status": "stopped"}

    async def _run_cycle(self):
        # Continuously send tasks until API quota exhaustion
        while self.is_running:
            prompt = random.choice(self.prompts)
            logger.info(f"Executing parsing task: {prompt}")

            # Ask Claude Opus
            claude_res = await self._run_task_with_retry(ask_claude, prompt, model=self.claude_model)
            if not self.is_running:
                break

            res_str_claude = str(claude_res).lower()
            if "quota" in res_str_claude or "429" in res_str_claude:
                logger.warning("Claude API quota exhausted or 429 received. Stopping cycle.")
                break

            # Ask Gemini Flash
            gemini_res = await self._run_task_with_retry(ask_gemini, prompt, model=self.gemini_model)
            if not self.is_running:
                break

            res_str_gemini = str(gemini_res).lower()
            if "quota" in res_str_gemini or "429" in res_str_gemini:
                logger.warning("Gemini API quota exhausted or 429 received. Stopping cycle.")
                break

            # Supplement with image
            image_url = await self.fetch_wikimedia_image("Technology")
            logger.info(f"Task complete. Image supplemented: {image_url}")

            # Short delay between requests in the same cycle to prevent immediate flooding
            await asyncio.sleep(5)

    async def run(self):
        while self.is_running:
            logger.info("Starting a new parsing/surfing cycle...")
            try:
                await self._run_cycle()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error in parsing cycle: {e}")

            if self.is_running:
                logger.info(f"Cycle finished. Waiting for {self.interval_seconds} seconds before the next cycle.")
                try:
                    await asyncio.sleep(self.interval_seconds)
                except asyncio.CancelledError:
                    break

# Global instance
parser_daemon = ParserDaemon()
