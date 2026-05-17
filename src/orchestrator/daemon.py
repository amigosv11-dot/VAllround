import asyncio
import logging
import httpx
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None
        self.seen_urls = set()
        self.client = None

    async def start(self):
        if self._task is not None:
            logger.warning("ParserDaemon уже запущен.")
            return

        self._stop_event.clear()
        if not getattr(self, 'client', None) or self.client.is_closed:
            self.client = httpx.AsyncClient(headers={"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"})

        self._task = asyncio.create_task(self._loop())
        logger.info("ParserDaemon запущен.")

    async def stop(self):
        logger.info("Остановка ParserDaemon...")
        self._stop_event.set()
        if self._task:
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        if self.client and not self.client.is_closed:
            await self.client.aclose()
        logger.info("ParserDaemon остановлен.")

    async def _loop(self):
        gsroffset = 0
        try:
            while not self._stop_event.is_set():
                try:
                    # Query Wikimedia Commons
                    url = "https://commons.wikimedia.org/w/api.php"
                    params = {
                        "action": "query",
                        "generator": "search",
                        "gsrsearch": "nature", # Just an example search term
                        "gsrnamespace": "6",
                        "gsroffset": gsroffset,
                        "format": "json",
                        "prop": "imageinfo",
                        "iiprop": "url"
                    }

                    response = await self.client.get(url, params=params)
                    response.raise_for_status()
                    data = response.json()

                    if "query" not in data or "pages" not in data["query"]:
                        gsroffset = 0
                        await asyncio.sleep(10)
                        continue

                    pages = data["query"]["pages"]
                    for page_id, page_info in pages.items():
                        if self._stop_event.is_set():
                            break

                        if "imageinfo" not in page_info or not page_info["imageinfo"]:
                            continue

                        image_url = page_info["imageinfo"][0]["url"]

                        if image_url in self.seen_urls:
                            continue

                        if not any(image_url.lower().endswith(ext) for ext in [".jpg", ".jpeg", ".png", ".webp"]):
                            continue

                        self.seen_urls.add(image_url)

                        # Process with Gemini
                        gemini_prompt = "Опиши, что ты видишь на этом изображении: " + image_url
                        try:
                            gemini_res = await asyncio.wait_for(ask_gemini(gemini_prompt), timeout=300)
                        except asyncio.TimeoutError:
                            logger.error(f"Gemini timeout for {image_url}")
                            continue
                        except Exception as e:
                            logger.error(f"Gemini error: {e}")
                            if "quota" in str(e).lower() or "429" in str(e):
                                await self._handle_quota_exhausted()
                                break
                            continue

                        if isinstance(gemini_res, dict):
                            gemini_text = gemini_res.get("text", "")
                            if gemini_res.get("status") == "error":
                                err = gemini_res.get("error", "")
                                if "quota" in err.lower() or "429" in err:
                                    await self._handle_quota_exhausted()
                                    break
                                continue
                        else:
                            gemini_text = str(gemini_res)

                        if not gemini_text:
                            continue

                        # Pass to Claude
                        claude_prompt = f"На основе следующего описания изображения, напиши короткий комментарий (парсинг/серфинг): {gemini_text}"
                        try:
                            claude_res = await asyncio.wait_for(ask_claude(claude_prompt), timeout=300)
                        except asyncio.TimeoutError:
                            logger.error(f"Claude timeout for {image_url}")
                            continue
                        except Exception as e:
                            logger.error(f"Claude error: {e}")
                            if "quota" in str(e).lower() or "429" in str(e):
                                await self._handle_quota_exhausted()
                                break
                            continue

                        if isinstance(claude_res, dict):
                            claude_text = claude_res.get("text", "")
                            if claude_res.get("status") == "error":
                                err = claude_res.get("error", "")
                                if "quota" in err.lower() or "429" in err:
                                    await self._handle_quota_exhausted()
                                    break
                                continue
                        else:
                            claude_text = str(claude_res)

                        logger.info(f"Successfully processed {image_url}")

                        # Sleep to be nice to APIs
                        await asyncio.sleep(5)

                    if "continue" in data and "gsroffset" in data["continue"]:
                        gsroffset = data["continue"]["gsroffset"]
                    else:
                        gsroffset = 0

                    # Also need to sleep in main loop
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=10)
                    except asyncio.TimeoutError:
                        pass

                except Exception as e:
                    logger.error(f"Error in Daemon loop: {e}")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=60)
                    except asyncio.TimeoutError:
                        pass
        finally:
            if self.client and not self.client.is_closed:
                await self.client.aclose()

    async def _handle_quota_exhausted(self):
        logger.warning("Квота исчерпана. Спим 5 часов.")
        try:
            if self.send_message_callback:
                await self.send_message_callback("Квота исчерпана. Сплю 5 часов...")
        except Exception as e:
            logger.error(f"Failed to send quota message: {e}")

        self.seen_urls.clear()
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=18000) # 5 hours
        except asyncio.TimeoutError:
            pass

        try:
            if self.send_message_callback and not self._stop_event.is_set():
                await self.send_message_callback("Просыпаюсь после 5 часов сна, продолжаю работу...")
        except Exception as e:
            logger.error(f"Failed to send wakeup message: {e}")
