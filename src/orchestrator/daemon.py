import asyncio
import logging
import httpx
import urllib.parse
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback=None):
        self._stop_event = asyncio.Event()
        self._task = None
        self.seen_urls = set()
        self.client = None
        self.send_message_callback = send_message_callback

    async def start(self):
        if self._task is None:
            self._stop_event.clear()
            if getattr(self, 'client', None) and self.client.is_closed:
                self.client = None
            self._task = asyncio.create_task(self._run())
            logger.info("[DAEMON] Started.")
        else:
            logger.info("[DAEMON] Already running.")

    async def stop(self):
        self._stop_event.set()
        if self._task:
            try:
                await asyncio.wait_for(self._task, timeout=5.0)
            except asyncio.TimeoutError:
                pass
            except asyncio.CancelledError:
                pass
            finally:
                self._task = None
        if self.client and not self.client.is_closed:
            await self.client.aclose()
        logger.info("[DAEMON] Stopped.")

    async def _run(self):
        try:
            self.client = httpx.AsyncClient(timeout=30.0, headers={"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"})
            prompt = "permission to run scripts to parse and surf\nОпиши подробно окружение на этом фото из Бангладеш с разных ракурсов для постановки сцены максимально приближенной к реальности."

            # Wikimedia Commons API endpoint and parameters for searching photos from Bangladesh
            search_params = {
                "action": "query",
                "generator": "search",
                "gsrsearch": "Bangladesh",
                "gsrnamespace": "6",  # filter to files
                "prop": "imageinfo",
                "iiprop": "url",
                "format": "json"
            }
            continue_token = None

            while not self._stop_event.is_set():
                params = search_params.copy()
                if continue_token:
                    params.update(continue_token)

                try:
                    resp = await self.client.get("https://commons.wikimedia.org/w/api.php", params=params)
                    if resp.status_code != 200:
                        logger.error(f"[DAEMON] HTTP error: {resp.status_code}")
                        await asyncio.sleep(5)
                        continue

                    data = resp.json()
                    if not data:
                        await asyncio.sleep(5)
                        continue

                    continue_token = data.get("continue")
                    pages = data.get("query", {}).get("pages", {})

                    found_new = False
                    for page_id, page_info in pages.items():
                        if self._stop_event.is_set():
                            break

                        image_info = page_info.get("imageinfo", [])
                        if not image_info:
                            continue

                        url = image_info[0].get("url")
                        if not url or url in self.seen_urls:
                            continue

                        ext = url.split('.')[-1].lower()
                        if ext not in ['jpg', 'jpeg', 'png', 'webp']:
                            continue

                        self.seen_urls.add(url)
                        found_new = True

                        logger.info(f"[DAEMON] Processing image: {url}")

                        # Process with Claude
                        claude_prompt = f"{prompt}\n\nImage URL: {url}"
                        claude_res = await ask_claude(claude_prompt)
                        claude_text = claude_res.get('text', '') if isinstance(claude_res, dict) else str(claude_res)

                        if claude_text:
                           if self.send_message_callback:
                               try:
                                   await self.send_message_callback(f"Claude analysis for {url}:\n{claude_text[:1000]}...")
                               except Exception as e:
                                   logger.error(f"[DAEMON] Callback error: {e}")

                        await asyncio.sleep(1) # Rate limit protection

                    if not found_new:
                         await asyncio.sleep(5)
                except Exception as e:
                    logger.error(f"[DAEMON] Processing error: {e}")
                    if "429" in str(e) or "quota" in str(e).lower():
                        await asyncio.sleep(300) # Sleep 5 min on quota
                    else:
                        await asyncio.sleep(5)

                # Ensure task yields control and sleeps before next query loop
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=10)
                except asyncio.TimeoutError:
                    pass
        except asyncio.CancelledError:
             pass
        finally:
            if self.send_message_callback:
                try:
                    await self.send_message_callback("Daemon shutdown complete.")
                except Exception as e:
                    logger.error(f"[DAEMON] Final callback error: {e}")
