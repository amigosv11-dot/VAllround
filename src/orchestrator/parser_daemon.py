import asyncio
import logging
import httpx
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self):
        self.is_running = False
        self._task = None
        self._gsroffset = 0

    async def start(self):
        if self.is_running:
            return
        self.is_running = True
        logger.info("ParserDaemon started")
        self._task = asyncio.create_task(self._loop())

    async def stop(self):
        if not self.is_running:
            return
        self.is_running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        logger.info("ParserDaemon stopped")

    async def _fetch_wikimedia_image(self):
        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "generator": "search",
            "gsrsearch": "filetype:bitmap",
            "gsrnamespace": 6,
            "gsrlimit": 1,
            "gsroffset": self._gsroffset,
            "prop": "imageinfo",
            "iiprop": "url|extmetadata",
            "format": "json"
        }

        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(url, params=params, timeout=10)
                data = response.json()

                self._gsroffset += 1

                if "query" in data and "pages" in data["query"]:
                    pages = data["query"]["pages"]
                    for page_id, page_data in pages.items():
                        if "imageinfo" in page_data and len(page_data["imageinfo"]) > 0:
                            image_url = page_data["imageinfo"][0].get("url")
                            title = page_data.get("title", "")
                            return {"url": image_url, "title": title}
        except Exception as e:
            logger.error(f"Error fetching wikimedia image: {e}")

        return None

    async def _loop(self):
        while self.is_running:
            logger.info("Starting parsing cycle...")
            try:
                await self._run_cycle()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Cycle error: {e}")

            if self.is_running:
                logger.info("Sleeping for 5 hours...")
                try:
                    await asyncio.sleep(18000)
                except asyncio.CancelledError:
                    break

    async def _run_cycle(self):
        claude_quota_exhausted = False
        gemini_quota_exhausted = False

        while self.is_running and not (claude_quota_exhausted and gemini_quota_exhausted):
            image_data = await self._fetch_wikimedia_image()
            image_context = ""
            if image_data:
                image_context = f"\nНайденное изображение: {image_data['title']} (URL: {image_data['url']})"

            prompt = (
                "Тебе дано разрешение на запуск скриптов для парсинга и серфинга. "
                "Проанализируй предоставленные данные и выполни задачу."
                f"{image_context}"
            )

            if not claude_quota_exhausted:
                try:
                    res = await asyncio.wait_for(
                        ask_claude(prompt, model="claude-3-opus-20240229"),
                        timeout=300
                    )

                    if res.get("status") == "error":
                        err_text = str(res.get("error", "")).lower()
                        if "quota" in err_text or "429" in err_text:
                            logger.info("Claude quota exhausted.")
                            claude_quota_exhausted = True
                    else:
                        payload = str(res).lower()
                        if "quota" in payload or "429" in payload:
                            logger.info("Claude quota exhausted (detected in payload).")
                            claude_quota_exhausted = True

                except asyncio.TimeoutError:
                    logger.warning("Claude request timed out. Restarting in next iteration.")
                except Exception as e:
                    logger.error(f"Claude error: {e}")

            if not gemini_quota_exhausted:
                try:
                    res = await asyncio.wait_for(
                        ask_gemini(prompt, model="gemini-2.0-flash"),
                        timeout=300
                    )

                    if res.get("status") == "error":
                        err_text = str(res.get("error", "")).lower()
                        if "quota" in err_text or "429" in err_text:
                            logger.info("Gemini quota exhausted.")
                            gemini_quota_exhausted = True
                    else:
                        payload = str(res).lower()
                        if "quota" in payload or "429" in payload:
                            logger.info("Gemini quota exhausted (detected in payload).")
                            gemini_quota_exhausted = True

                except asyncio.TimeoutError:
                    logger.warning("Gemini request timed out. Restarting in next iteration.")
                except Exception as e:
                    logger.error(f"Gemini error: {e}")

            if not self.is_running:
                break

            await asyncio.sleep(5)
