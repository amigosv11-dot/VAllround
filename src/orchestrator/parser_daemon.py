import asyncio
import logging
import random
import httpx
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self):
        self.running = False
        self._task = None
        self._image_offset = 0

    async def _fetch_wiki_image(self) -> str:
        """Fetch an image from Wikimedia Commons to supplement tasks."""
        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "generator": "search",
            "gsrsearch": "filetype:bitmap",
            "gsrnamespace": 6, # File namespace
            "gsrlimit": 1,
            "gsroffset": self._image_offset,
            "prop": "imageinfo",
            "iiprop": "url",
            "format": "json"
        }

        self._image_offset += 1

        try:
            async with httpx.AsyncClient() as client:
                resp = await client.get(url, params=params)
                data = resp.json()
                pages = data.get("query", {}).get("pages", {})
                for page_id, page_data in pages.items():
                    imageinfo = page_data.get("imageinfo", [])
                    if imageinfo:
                        return imageinfo[0].get("url", "")
        except Exception as e:
            logger.error(f"[Daemon] Error fetching wiki image: {e}")
        return ""

    async def _worker_loop(self):
        """Main loop that runs every 5 hours"""
        while self.running:
            logger.info("[Daemon] Starting 5-hour parsing cycle.")

            # Sub-loop for continuous tasking until quota exhausted
            quota_exhausted = False
            while self.running and not quota_exhausted:
                # Prepare context
                wiki_img = await self._fetch_wiki_image()
                img_context = f"\nКстати, вот случайное изображение из Wikimedia: {wiki_img}\n" if wiki_img else ""

                base_prompt = (
                    "Тебе дано разрешение на запуск скриптов. "
                    "Твоя задача — парсить и серфить сеть (используя доступные тебе инструменты). "
                    "Проанализируй текущие тренды."
                    f"{img_context}"
                )

                # Pick model randomly or run both
                models = [("claude", "claude-opus"), ("gemini", "gemini-2.0-flash")]

                for m_type, m_name in models:
                    if not self.running:
                        break

                    logger.info(f"[Daemon] Sending task to {m_name}...")

                    try:
                        # Timeout wrapper for hanging queries
                        if m_type == "claude":
                            resp = await asyncio.wait_for(ask_claude(base_prompt, model=m_name), timeout=300)
                        else:
                            resp = await asyncio.wait_for(ask_gemini(base_prompt, model=m_name), timeout=300)

                        logger.info(f"[Daemon] {m_name} status: {resp.get('status')}")

                        # Check for quota exhaustion
                        if resp.get('status') == 'error':
                            err_text = str(resp.get('error', '')).lower()
                            if 'quota' in err_text or '429' in err_text:
                                logger.warning(f"[Daemon] Quota exhausted for {m_name}. Stopping sub-loop.")
                                quota_exhausted = True
                                break

                    except asyncio.TimeoutError:
                        logger.error(f"[Daemon] Timeout for {m_name}, restarting query in next tick.")
                    except Exception as e:
                        logger.error(f"[Daemon] Error running model {m_name}: {e}")

                # Small sleep to avoid spamming the local CPU too hard between requests
                await asyncio.sleep(5)

            if not self.running:
                break

            logger.info("[Daemon] Cycle complete or quota hit. Waiting 5 hours...")

            # Sleep 5 hours (18000 seconds), interruptible
            for _ in range(18000):
                if not self.running:
                    break
                await asyncio.sleep(1)

    async def start(self):
        if not self.running:
            self.running = True
            self._task = asyncio.create_task(self._worker_loop())
            logger.info("[Daemon] ParserDaemon started.")

    async def stop(self):
        if self.running:
            self.running = False
            if self._task:
                self._task.cancel()
                try:
                    await self._task
                except asyncio.CancelledError:
                    pass
            logger.info("[Daemon] ParserDaemon stopped.")

parser_daemon = ParserDaemon()
