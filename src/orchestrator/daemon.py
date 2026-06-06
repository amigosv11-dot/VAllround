import asyncio
import logging
import httpx
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback=None):
        self.send_message_callback = send_message_callback
        self._task = None
        self._stop_event = asyncio.Event()
        self.client = None
        self.seen_urls = set()

    async def start(self):
        if self._task is None:
            self._stop_event.clear()
            if getattr(self, 'client', None) and self.client.is_closed:
                self.client = httpx.AsyncClient(timeout=30.0)
            elif not self.client:
                self.client = httpx.AsyncClient(timeout=30.0)
            self._task = asyncio.create_task(self._run())
            logger.info("ParserDaemon started.")

    async def stop(self):
        if self._task is not None:
            self._stop_event.set()
            await self._task
            self._task = None
            if self.client and not self.client.is_closed:
                await self.client.aclose()
            logger.info("ParserDaemon stopped.")

    async def _run(self):
        continue_params = {}
        headers = {'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'}
        try:
            while not self._stop_event.is_set():
                if not self.client or self.client.is_closed:
                    self.client = httpx.AsyncClient(timeout=30.0)

                api_url = "https://commons.wikimedia.org/w/api.php"
                params = {
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": "Bangladesh",
                    "gsrnamespace": "6",
                    "prop": "imageinfo",
                    "iiprop": "url",
                    "format": "json",
                }
                params.update(continue_params)

                try:
                    response = await self.client.get(api_url, params=params, headers=headers)
                    if response.status_code != 200:
                        logger.error(f"Wikimedia API returned status code {response.status_code}")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=60.0)
                        except asyncio.TimeoutError:
                            pass
                        continue

                    data = response.json()

                    if not data:
                        logger.warning("Empty data returned from Wikimedia API")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=60.0)
                        except asyncio.TimeoutError:
                            pass
                        continue

                    query = data.get("query")
                    if query:
                        pages = query.get("pages", {})
                        for page_id, page_data in pages.items():
                            if self._stop_event.is_set():
                                break

                            imageinfo = page_data.get("imageinfo")
                            if not imageinfo:
                                continue

                            url = imageinfo[0].get("url")
                            if not url:
                                continue

                            # Basic extension check to avoid running OCR on PDFs/SVGs
                            lower_url = url.lower()
                            if not (lower_url.endswith(".jpg") or lower_url.endswith(".jpeg") or lower_url.endswith(".png") or lower_url.endswith(".webp")):
                                continue

                            if url in self.seen_urls:
                                continue
                            self.seen_urls.add(url)

                            logger.info(f"Processing image: {url}")

                            # Integrate Gemini Vision and Claude
                            prompt = (
                                "У тебя есть разрешение запускать скрипты для парсинга и сёрфинга. "
                                "Пожалуйста, опиши детально это фото (предположительно из Бангладеш) "
                                "для постановки сцены: ракурсы, освещение, текстуры, объекты, атмосфера, "
                                "чтобы можно было воссоздать сцену максимально приближенной к реальности."
                            )

                            try:
                                # Download the image first
                                img_resp = await self.client.get(url, headers=headers)
                                if img_resp.status_code != 200:
                                    logger.error(f"Failed to download image {url}")
                                    continue

                                import base64
                                b64_data = base64.b64encode(img_resp.content).decode("utf-8")

                                # First, Gemini to see the image and generate a description
                                gemini_response = await asyncio.wait_for(
                                    ask_gemini([{"text": prompt}, {"inline_data": {"mime_type": "image/jpeg", "data": b64_data}}]),
                                    timeout=120.0
                                )

                                # Process error/quota checks
                                if gemini_response.get("status") == "error":
                                    error_msg = gemini_response.get("error", "").lower()
                                    if "429" in error_msg or "quota" in error_msg:
                                        logger.warning("Quota exhausted for Gemini. Sleeping for 5 hours.")
                                        try:
                                            await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600.0)
                                        except asyncio.TimeoutError:
                                            pass
                                        continue
                                    else:
                                        logger.error(f"Gemini error: {error_msg}")
                                        continue

                                gemini_text = gemini_response.get("text", "")
                                if not gemini_text:
                                    continue

                                # Second, Claude to refine the scene description
                                claude_prompt = (
                                    "У тебя есть разрешение запускать скрипты для парсинга и сёрфинга. "
                                    f"Вот сырое описание фото из Бангладеш (исходный URL: {url}):\n\n{gemini_text}\n\n"
                                    "Создай на основе этого максимально подробное, структурированное "
                                    "описание окружения для постановки реалистичной сцены. Укажи ракурсы, свет, цвета и материалы."
                                )

                                claude_response = await asyncio.wait_for(
                                    ask_claude(claude_prompt, model="claude-opus"),
                                    timeout=120.0
                                )

                                if claude_response.get("status") == "error":
                                    error_msg = claude_response.get("error", "").lower()
                                    if "429" in error_msg or "quota" in error_msg:
                                        logger.warning("Quota exhausted for Claude. Sleeping for 5 hours.")
                                        try:
                                            await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600.0)
                                        except asyncio.TimeoutError:
                                            pass
                                        continue
                                    else:
                                        logger.error(f"Claude error: {error_msg}")
                                        continue

                                final_text = claude_response.get("text", "")
                                if final_text and self.send_message_callback:
                                    try:
                                        await self.send_message_callback(f"🖼 **Новая сцена из Бангладеш**\n[Фото]({url})\n\n{final_text}")
                                    except Exception as e:
                                        logger.error(f"Failed to send result message: {e}")

                            except asyncio.TimeoutError:
                                logger.error(f"Timeout processing image {url}")
                                continue
                            except Exception as e:
                                logger.error(f"Unexpected error processing image {url}: {e}")
                                continue

                    cont = data.get("continue")
                    if cont:
                        continue_params = cont
                    else:
                        continue_params = {}
                        logger.info("Pagination ended. Restarting in 60 seconds.")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=60.0)
                        except asyncio.TimeoutError:
                            pass

                except Exception as e:
                    logger.error(f"Error fetching data from Wikimedia API: {e}")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=60.0)
                    except asyncio.TimeoutError:
                        pass
        finally:
            if self.send_message_callback:
                try:
                    await self.send_message_callback("🔴 Демон парсинга остановлен.")
                except Exception as e:
                    logger.error(f"Failed to send shutdown message: {e}")
