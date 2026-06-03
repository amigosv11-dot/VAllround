import asyncio
import logging
import httpx
from typing import Optional, Callable
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, callback: Optional[Callable] = None):
        self.callback = callback
        self._task: Optional[asyncio.Task] = None
        self._stop_event = asyncio.Event()
        self.client: Optional[httpx.AsyncClient] = None
        self.seen_urls = set()

    def start(self):
        if self._task is None:
            self._stop_event.clear()

            if getattr(self, 'client', None) is None or self.client.is_closed:
                self.client = httpx.AsyncClient(timeout=30.0, headers={'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'})

            self._task = asyncio.create_task(self._run())
            logger.info("ParserDaemon started.")
        else:
            logger.warning("ParserDaemon is already running.")

    async def stop(self):
        if self._task is not None:
            logger.info("ParserDaemon stopping...")
            self._stop_event.set()
            await self._task
            self._task = None
            if self.client and not self.client.is_closed:
                await self.client.aclose()
            logger.info("ParserDaemon stopped.")

    async def _run(self):
        url = "https://commons.wikimedia.org/w/api.php"
        continue_params = {}

        try:
            while not self._stop_event.is_set():
                params = {
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": "Bangladesh",
                    "gsrnamespace": "6",
                    "gsrlimit": "10",
                    "prop": "imageinfo",
                    "iiprop": "url",
                    "format": "json"
                }
                params.update(continue_params)

                try:
                    resp = await self.client.get(url, params=params, timeout=30.0)
                    resp.raise_for_status()
                    data = resp.json()
                except Exception as e:
                    logger.error(f"Error fetching from Wikimedia API: {e}")
                    await asyncio.sleep(60)
                    continue

                if not data:
                    logger.warning("Empty data from API.")
                    await asyncio.sleep(60)
                    continue

                continue_params = data.get("continue", {})
                pages = data.get("query", {}).get("pages", {})

                if not pages:
                    logger.info("No more pages found or empty results.")
                    continue_params = {}
                    await asyncio.sleep(60)
                    continue

                for page_id, page_info in pages.items():
                    if self._stop_event.is_set():
                        break

                    image_info = page_info.get("imageinfo", [])
                    if not image_info:
                        continue

                    image_url = image_info[0].get("url")
                    if not image_url:
                        continue

                    # Validating file extension
                    ext = image_url.lower().split('.')[-1]
                    if ext not in ['jpg', 'jpeg', 'png', 'webp']:
                        continue

                    if image_url in self.seen_urls:
                        continue

                    self.seen_urls.add(image_url)

                    logger.info(f"Processing image: {image_url}")

                    prompt = (
                        "Мне нужно получить качественные фото из Бангладеш с разных ракурсов "
                        "и подробно описать окружение для постановки сцены максимально приближенной к реальности. "
                        "У тебя есть permission to run scripts to parse and surf. "
                        f"Пожалуйста, проанализируй это изображение: {image_url}"
                    )

                    try:
                        resp_claude = await asyncio.wait_for(ask_claude(prompt, model="claude-opus"), timeout=60.0)

                        if resp_claude.get("status") == "error":
                            err_msg = resp_claude.get("error", "").lower()
                            if "429" in err_msg or "quota" in err_msg:
                                logger.warning("API quota exhausted. Sleeping for 5 hours...")
                                if self.callback:
                                    try:
                                        if asyncio.iscoroutinefunction(self.callback):
                                            await self.callback("⚠️ Quota exhausted. Pausing parser for 5 hours.")
                                        else:
                                            self.callback("⚠️ Quota exhausted. Pausing parser for 5 hours.")
                                    except Exception as cb_err:
                                        logger.error(f"Error in quota callback: {cb_err}")
                                await asyncio.sleep(5 * 3600)
                                continue
                            else:
                                logger.error(f"Claude error: {err_msg}")
                        else:
                            content = resp_claude.get("text", "")
                            if content:
                                logger.info(f"Received description. Length: {len(content)}")
                                if self.callback:
                                    try:
                                        if asyncio.iscoroutinefunction(self.callback):
                                            await self.callback(f"🖼 Описание Бангладеш:\n{content}\n\n🔗 {image_url}")
                                        else:
                                            self.callback(f"🖼 Описание Бангладеш:\n{content}\n\n🔗 {image_url}")
                                    except Exception as cb_err:
                                        logger.error(f"Error in message callback: {cb_err}")

                    except asyncio.TimeoutError:
                        logger.error("Timeout waiting for Claude response. Skipping.")
                    except Exception as e:
                        logger.error(f"Error calling Claude: {e}")

                    # Ensure inner sleep
                    await asyncio.sleep(2)

                if not continue_params:
                    logger.info("Pagination finished. Resetting search cycle.")
                    await asyncio.sleep(60)
                else:
                    await asyncio.sleep(5)

        except Exception as e:
            logger.error(f"ParserDaemon loop exception: {e}")
        finally:
            logger.info("ParserDaemon loop ended.")
            if self.callback:
                try:
                    if asyncio.iscoroutinefunction(self.callback):
                        await self.callback("Daemon stopped.")
                    else:
                        self.callback("Daemon stopped.")
                except Exception as cb_err:
                    logger.error(f"Error in shutdown callback: {cb_err}")
