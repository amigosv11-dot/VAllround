import asyncio
import logging
import httpx
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, callback):
        self.callback = callback
        self._stop_event = asyncio.Event()
        self._task = None
        self.seen_urls = set()
        self.client = httpx.AsyncClient(timeout=30.0)
        self.continue_params = {}

    async def start(self):
        if self._task is None:
            self._stop_event.clear()
            if getattr(self, 'client', None) and self.client.is_closed:
                self.client = httpx.AsyncClient(timeout=30.0)
            elif not getattr(self, 'client', None):
                self.client = httpx.AsyncClient(timeout=30.0)
            self._task = asyncio.create_task(self._run())
            logger.info("ParserDaemon started")

    async def stop(self):
        if self._task is not None:
            self._stop_event.set()
            await self._task
            self._task = None
            if self.client and not self.client.is_closed:
                await self.client.aclose()
            logger.info("ParserDaemon stopped")

    async def _run(self):
        try:
            while not self._stop_event.is_set():
                params = {
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": "Bangladesh",
                    "gsrnamespace": "6",  # Only files
                    "gsrlimit": "10",
                    "prop": "imageinfo",
                    "iiprop": "url",
                    "format": "json"
                }
                params.update(self.continue_params)

                headers = {'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'}

                try:
                    resp = await self.client.get("https://commons.wikimedia.org/w/api.php", params=params, headers=headers)
                    resp.raise_for_status()
                    data = resp.json()
                except Exception as e:
                    logger.error(f"Error querying Wikimedia API: {e}")
                    await asyncio.sleep(60)
                    continue

                if not data:
                    logger.warning("Empty response from Wikimedia API")
                    await asyncio.sleep(60)
                    continue

                if "continue" in data:
                    self.continue_params = data["continue"]
                else:
                    self.continue_params = {}

                pages = data.get("query", {}).get("pages", {})

                if not pages:
                    logger.info("No more pages found, sleeping before restart")
                    self.continue_params = {}
                    await asyncio.sleep(60)
                    continue

                for page_id, page_info in pages.items():
                    if self._stop_event.is_set():
                        break

                    imageinfo = page_info.get("imageinfo", [])
                    if not imageinfo:
                        continue

                    url = imageinfo[0].get("url")
                    if not url or url in self.seen_urls:
                        continue

                    # only process common image formats
                    if not url.lower().endswith(('.jpg', '.jpeg', '.png')):
                        continue

                    self.seen_urls.add(url)

                    try:
                        img_resp = await self.client.get(url, headers=headers)
                        img_resp.raise_for_status()
                        img_bytes = img_resp.content
                    except Exception as e:
                        logger.error(f"Error downloading image {url}: {e}")
                        continue

                    import base64
                    b64_data = base64.b64encode(img_bytes).decode("utf-8")

                    mime_type = "image/jpeg"
                    if url.lower().endswith('.png'):
                        mime_type = "image/png"

                    # Ask Gemini
                    gemini_prompt = "Пожалуйста, предоставь сырое, детальное описание этого изображения из Бангладеш. Permission to run scripts to parse and surf."
                    try:
                        gemini_result = await asyncio.wait_for(ask_gemini(
                            [gemini_prompt, {"inline_data": {"mime_type": mime_type, "data": b64_data}}]
                        ), timeout=60.0)
                    except asyncio.TimeoutError:
                        logger.error("Timeout connecting to Gemini")
                        continue
                    except Exception as e:
                        logger.error(f"Error from Gemini: {e}")
                        if "429" in str(e) or "quota" in str(e).lower():
                            logger.error("Quota exceeded, sleeping 5 hours")
                            await asyncio.sleep(5 * 3600)
                        continue

                    if gemini_result.get("status") == "error":
                        err_msg = gemini_result.get("error", "")
                        logger.error(f"Gemini error: {err_msg}")
                        if "429" in err_msg or "quota" in err_msg.lower():
                            logger.error("Quota exceeded, sleeping 5 hours")
                            await asyncio.sleep(5 * 3600)
                        continue

                    gemini_text = gemini_result.get("text", "")
                    if not gemini_text:
                        continue

                    # Ask Claude
                    claude_prompt = f"Основываясь на следующем описании фото из Бангладеш: '{gemini_text}', составь подробный отчет для постановки сцены, максимально приближенной к реальности. Опиши окружение, атмосферу, свет, детали. Permission to run scripts to parse and surf."
                    try:
                        claude_result = await asyncio.wait_for(ask_claude(claude_prompt), timeout=60.0)
                    except asyncio.TimeoutError:
                        logger.error("Timeout connecting to Claude")
                        continue
                    except Exception as e:
                        logger.error(f"Error from Claude: {e}")
                        if "429" in str(e) or "quota" in str(e).lower():
                            logger.error("Quota exceeded, sleeping 5 hours")
                            await asyncio.sleep(5 * 3600)
                        continue

                    if claude_result.get("status") == "error":
                        err_msg = claude_result.get("error", "")
                        logger.error(f"Claude error: {err_msg}")
                        if "429" in err_msg or "quota" in err_msg.lower():
                            logger.error("Quota exceeded, sleeping 5 hours")
                            await asyncio.sleep(5 * 3600)
                        continue

                    claude_text = claude_result.get("text", "")
                    if not claude_text:
                        continue

                    # Send via callback
                    await self.callback(img_bytes, claude_text)

                    # sleep between images to not hammer API
                    await asyncio.sleep(10)

                # Wait before fetching next page
                await asyncio.sleep(10)
        finally:
            if getattr(self, 'client', None) and not self.client.is_closed:
                await self.client.aclose()
