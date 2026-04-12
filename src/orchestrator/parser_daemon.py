import asyncio
import logging
import httpx
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self):
        self.running = False
        self._task = None
        self.cycle_interval = 5 * 3600  # 5 hours

    async def start(self):
        if self.running:
            return
        self.running = True
        logger.info("[Daemon] Starting Parser Daemon...")
        self._task = asyncio.create_task(self._run_cycle())

    async def stop(self):
        if not self.running:
            return
        self.running = False
        logger.info("[Daemon] Stopping Parser Daemon...")
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def fetch_wikimedia_image(self):
        try:
            async with httpx.AsyncClient() as client:
                url = "https://en.wikipedia.org/w/api.php?action=query&prop=pageimages&format=json&piprop=original&generator=random&grnnamespace=0"
                response = await client.get(url, timeout=10.0)
                data = response.json()
                pages = data.get("query", {}).get("pages", {})
                for page_id, page_data in pages.items():
                    if "original" in page_data:
                        return page_data["original"]["source"]
        except Exception as e:
            logger.error(f"[Daemon] Error fetching image: {e}")
        return None

    async def _run_cycle(self):
        prompt = "Пожалуйста, проведи парсинг/серфинг последних новостей по ИИ. Найди самые интересные и верни выжимку."

        while self.running:
            logger.info("[Daemon] Cycle started. Giving permissions to run scripts...")

            # Fetch an image to supplement
            image_url = await self.fetch_wikimedia_image()
            if image_url:
                logger.info(f"[Daemon] Fetched supplemental image: {image_url}")

            # Claude Opus Task - run until quota is exhausted
            logger.info("[Daemon] Tasking Claude Opus until quota exhaustion...")
            claude_quota_exhausted = False
            while self.running and not claude_quota_exhausted:
                try:
                    res_claude = await asyncio.wait_for(ask_claude(prompt, model="claude-3-opus-20240229"), timeout=300)
                    if res_claude.get("status") == "error":
                        if "quota" in str(res_claude.get("error", "")).lower():
                            logger.warning("[Daemon] Claude Opus quota exhausted!")
                            claude_quota_exhausted = True
                        else:
                            logger.error(f"[Daemon] Claude Opus error: {res_claude.get('error')}")
                            # Give a small pause on unknown errors before retry
                            await asyncio.sleep(10)
                    else:
                        logger.info(f"[Daemon] Claude Opus succeeded. Length: {len(res_claude.get('text', ''))}")
                except asyncio.TimeoutError:
                    logger.warning("[Daemon] Claude Opus timed out, restarting wrapper...")
                    continue
                except Exception as e:
                    logger.error(f"[Daemon] Claude Opus unexpected error: {e}")
                    await asyncio.sleep(10)

            # Gemini Flash Task - run until quota is exhausted
            logger.info("[Daemon] Tasking Gemini Flash until quota exhaustion...")
            gemini_quota_exhausted = False
            while self.running and not gemini_quota_exhausted:
                try:
                    res_gemini = await asyncio.wait_for(ask_gemini(prompt, model="gemini-1.5-flash"), timeout=300)
                    if res_gemini.get("status") == "error":
                        if "quota" in str(res_gemini.get("error", "")).lower() or "429" in str(res_gemini.get("error", "")):
                            logger.warning("[Daemon] Gemini Flash quota exhausted!")
                            gemini_quota_exhausted = True
                        else:
                            logger.error(f"[Daemon] Gemini Flash error: {res_gemini.get('error')}")
                            await asyncio.sleep(10)
                    else:
                        logger.info(f"[Daemon] Gemini Flash succeeded. Length: {len(res_gemini.get('text', ''))}")
                except asyncio.TimeoutError:
                    logger.warning("[Daemon] Gemini Flash timed out, restarting wrapper...")
                    continue
                except Exception as e:
                    logger.error(f"[Daemon] Gemini Flash unexpected error: {e}")
                    await asyncio.sleep(10)

            logger.info(f"[Daemon] Cycle finished (quotas exhausted). Sleeping for {self.cycle_interval} seconds...")

            try:
                await asyncio.sleep(self.cycle_interval)
            except asyncio.CancelledError:
                break
