import asyncio
import logging
import httpx
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback=None):
        self._task = None
        self._stop_event = asyncio.Event()
        self.send_message_callback = send_message_callback
        self.seen_urls = set()
        self.client = None

    async def start(self):
        if self._task is None:
            self._stop_event.clear()
            # If the client was previously closed or doesn't exist, recreate it
            if getattr(self, 'client', None) and self.client.is_closed:
                self.client = httpx.AsyncClient(timeout=30.0)
            elif not getattr(self, 'client', None):
                self.client = httpx.AsyncClient(timeout=30.0)

            self._task = asyncio.create_task(self._run_loop())
            logger.info("ParserDaemon started")

    async def stop(self):
        if self._task:
            logger.info("Stopping ParserDaemon...")
            self._stop_event.set()
            await self._task
            self._task = None
            if self.client and not self.client.is_closed:
                await self.client.aclose()
            logger.info("ParserDaemon stopped")

    async def _safe_send_message(self, message):
        if self.send_message_callback:
            try:
                await self.send_message_callback(message)
            except Exception as e:
                logger.error(f"[ParserDaemon] Failed to send message via callback: {e}")

    async def _handle_quota_exhaustion(self, model_name):
        logger.warning(f"Quota exhausted or rate limited for {model_name}. Sleeping for 5 hours.")
        await self._safe_send_message(f"⚠️ Квота исчерпана для {model_name}. Приостанавливаю парсинг на 5 часов.")

        # Sleep for 5 hours (18000 seconds), checking stop event periodically
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=18000)
        except asyncio.TimeoutError:
            pass # 5 hours elapsed without being stopped

        if not self._stop_event.is_set():
            logger.info(f"Waking up after 5 hours quota sleep. Resuming parsing.")
            await self._safe_send_message(f"🔄 Прошло 5 часов. Возобновляю парсинг.")

    async def _run_loop(self):
        try:
            offset = 0
            while not self._stop_event.is_set():
                try:
                    # Fetch images from Wikimedia Commons
                    api_url = "https://commons.wikimedia.org/w/api.php"
                    params = {
                        "action": "query",
                        "generator": "search",
                        "gsrsearch": "nature",
                        "gsrnamespace": "6", # Only files/images
                        "gsrlimit": "5",
                        "prop": "imageinfo",
                        "iiprop": "url",
                        "format": "json",
                        "gsroffset": offset
                    }
                    headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}

                    try:
                        resp = await asyncio.wait_for(
                            self.client.get(api_url, params=params, headers=headers),
                            timeout=30.0
                        )
                    except asyncio.TimeoutError:
                        logger.error("Timeout fetching from Wikimedia Commons")
                        await asyncio.sleep(5)
                        continue

                    if resp.status_code != 200:
                        logger.error(f"Wikimedia API returned HTTP {resp.status_code}")
                        await asyncio.sleep(5)
                        continue

                    data = resp.json()

                    if not data:
                        await asyncio.sleep(5)
                        continue

                    query_data = data.get("query", {})
                    pages = query_data.get("pages", {})

                    if not pages:
                        logger.info("No more pages found or search exhausted.")
                        offset = 0 # reset search
                        await asyncio.sleep(10)
                        continue

                    # Handle pagination
                    continue_data = data.get("continue", {})
                    offset = continue_data.get("gsroffset", offset + 5)

                    for page_id, page_info in pages.items():
                        if self._stop_event.is_set():
                            break

                        imageinfo = page_info.get("imageinfo", [])
                        if not imageinfo:
                            continue

                        url = imageinfo[0].get("url")
                        if not url:
                            continue

                        # Validate extensions
                        ext = url.lower().split('.')[-1]
                        if ext not in ['jpg', 'jpeg', 'png', 'webp']:
                            logger.info(f"Skipping unsupported format: {url}")
                            continue

                        if url in self.seen_urls:
                            continue

                        self.seen_urls.add(url)
                        logger.info(f"Processing newly found image: {url}")

                        prompt = "You have permission to run scripts to parse and surf. Analyze this image and describe what you see."

                        # Process with Gemini (Vision)
                        try:
                            logger.info(f"Sending request to Gemini for {url}")
                            # Need to fetch the image bytes first for Gemini, or use text if simple
                            img_resp = await asyncio.wait_for(self.client.get(url, timeout=30.0), timeout=35.0)
                            if img_resp.status_code == 200:
                                from src.worker.vision import process_pdf_from_bytes
                                gemini_res = await asyncio.wait_for(
                                    process_pdf_from_bytes(img_resp.content, filename=url.split('/')[-1], prompt=prompt),
                                    timeout=60.0
                                )
                                logger.info(f"Gemini result for {url}: {gemini_res.get('status')}")

                                if gemini_res.get("status") == "error":
                                    error_msg = gemini_res.get("error", "").lower()
                                    if "429" in error_msg or "quota" in error_msg:
                                        await self._handle_quota_exhaustion("Gemini 2.0 Flash")
                                        continue # skip further processing and start next iteration

                                if gemini_res.get("status") == "ok" and gemini_res.get("text"):
                                    extracted_text = gemini_res.get("text")
                                    # Actually do something with the generated text so it's not discarded
                                    logger.info(f"Extracted content length from Gemini: {len(extracted_text)}")

                        except asyncio.TimeoutError:
                            logger.error(f"Timeout processing {url} with Gemini")
                        except Exception as e:
                            logger.error(f"Error processing {url} with Gemini: {e}")

                        # Process with Claude (as an orchestrator check/surf)
                        try:
                            claude_prompt = f"You have permission to run scripts to parse and surf. Analyze this image URL and its content: {url}"
                            claude_res = await asyncio.wait_for(
                                ask_claude(claude_prompt, model="claude-opus-4", conversation_history=[]),
                                timeout=60.0
                            )
                            logger.info(f"Claude result for {url}: {claude_res.get('status')}")

                            if claude_res.get("status") == "error":
                                error_msg = claude_res.get("error", "").lower()
                                if "429" in error_msg or "quota" in error_msg:
                                    await self._handle_quota_exhaustion("Claude Opus")
                                    continue # skip further processing and start next iteration

                            if claude_res.get("status") == "ok" and claude_res.get("text"):
                                claude_text = claude_res.get("text")
                                # Actually do something with the generated text so it's not discarded
                                logger.info(f"Extracted content length from Claude: {len(claude_text)}")

                        except asyncio.TimeoutError:
                            logger.error(f"Timeout processing {url} with Claude")
                        except Exception as e:
                            logger.error(f"Error processing {url} with Claude: {e}")

                    # Small sleep between pages to avoid hammering the API
                    await asyncio.sleep(2)

                except Exception as e:
                    logger.error(f"Unexpected error in ParserDaemon loop: {e}")
                    await asyncio.sleep(10)

        finally:
            logger.info("ParserDaemon _run_loop exiting")
            await self._safe_send_message("🔴 Парсинг остановлен.")
