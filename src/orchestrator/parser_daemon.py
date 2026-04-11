import asyncio
import logging
import httpx
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini
from src.core.firestore import add_doc

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self):
        self.is_running = False
        self._task = None
        self.prompt = (
            "Сгенерируй подробное текстовое описание окружения в Бангладеш "
            "для постановки сцены, максимально приближенной к реальности, "
            "с разных ракурсов, а также предложи поисковые запросы для поиска "
            "соответствующих качественных фотографий."
        )
        self.sleep_interval = 18000  # 5 hours

    async def start(self):
        if self.is_running:
            logger.info("ParserDaemon is already running.")
            return
        self.is_running = True
        self._task = asyncio.create_task(self._cycle())
        logger.info("ParserDaemon started.")

    async def stop(self):
        if not self.is_running:
            logger.info("ParserDaemon is not running.")
            return
        self.is_running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info("ParserDaemon stopped.")

    async def fetch_and_describe(self):
        """Fetch photos and describe the scene."""
        result = {"photos": [], "description": ""}

        # 1. Fetch images from Wikimedia Commons
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                url = "https://commons.wikimedia.org/w/api.php"
                params = {
                    "action": "query",
                    "format": "json",
                    "generator": "categorymembers",
                    "gcmtitle": "Category:Landscapes_of_Bangladesh",
                    "gcmtype": "file",
                    "gcmlimit": 5,
                    "prop": "imageinfo",
                    "iiprop": "url",
                    "utf8": 1
                }
                headers = {"User-Agent": "VAllroundBot/1.0 (vallround@example.com) httpx"}
                res = await client.get(url, params=params, headers=headers)
                data = res.json()
                pages = data.get("query", {}).get("pages", {})
                urls = []
                for page_info in pages.values():
                    imageinfo = page_info.get("imageinfo", [])
                    if imageinfo:
                        urls.append(imageinfo[0].get("url"))
                result["photos"] = urls
        except Exception as e:
            logger.error(f"ParserDaemon: Failed to fetch photos: {e}")

        # 2. Describe environment using Gemini (faster than Claude for this demo)
        try:
            async with asyncio.timeout(60.0):
                gemini_res = await ask_gemini(self.prompt, model="gemini-1.5-flash")
                if gemini_res.get("status") == "ok":
                    result["description"] = gemini_res.get("text", "")
        except Exception as e:
            logger.error(f"ParserDaemon: Failed to get description: {e}")

        return result

    async def _cycle(self):
        while self.is_running:
            logger.info("ParserDaemon: starting a new parsing cycle.")
            try:
                result = await self.fetch_and_describe()
                if result.get("description") or result.get("photos"):
                    await add_doc("parser_results", {
                        "prompt": self.prompt,
                        "description": result.get("description", ""),
                        "photos": result.get("photos", [])
                    })
                    logger.info("ParserDaemon: Cycle completed and saved to Firestore.")
                else:
                    logger.warning("ParserDaemon: Cycle completed but no data fetched.")

            except asyncio.CancelledError:
                logger.info("ParserDaemon: cycle cancelled.")
                break
            except Exception as e:
                logger.error(f"ParserDaemon: Unexpected error in cycle: {e}")

            logger.info(f"ParserDaemon: sleeping for {self.sleep_interval} seconds.")
            try:
                await asyncio.sleep(self.sleep_interval)
            except asyncio.CancelledError:
                logger.info("ParserDaemon: sleep cancelled.")
                break
