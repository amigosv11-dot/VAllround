import asyncio
import logging
import httpx
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self):
        self._task = None
        self._stop_event = asyncio.Event()
        self.seen_urls = set()
        self.client = None

    async def start(self):
        if self._task is None:
            if getattr(self, 'client', None) and self.client.is_closed:
                self.client = httpx.AsyncClient()
            elif getattr(self, 'client', None) is None:
                self.client = httpx.AsyncClient()
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run())
            logger.info("[DAEMON] ParserDaemon started.")

    async def stop(self):
        if self._task is not None:
            self._stop_event.set()
            try:
                await asyncio.wait_for(self._task, timeout=5.0)
            except asyncio.TimeoutError:
                logger.warning("[DAEMON] ParserDaemon task timeout on stop.")
            self._task = None
            if getattr(self, 'client', None) and not self.client.is_closed:
                await self.client.aclose()
            logger.info("[DAEMON] ParserDaemon stopped.")

    async def _run(self):
        continue_params = {}
        try:
            while not self._stop_event.is_set():
                if not self.client:
                    self.client = httpx.AsyncClient()

                try:
                    url = "https://commons.wikimedia.org/w/api.php"
                    params = {
                        "action": "query",
                        "generator": "search",
                        "gsrsearch": "nature",
                        "gsrnamespace": "6",
                        "prop": "imageinfo",
                        "iiprop": "url",
                        "format": "json"
                    }
                    params.update(continue_params)

                    response = await self.client.get(url, params=params, timeout=30.0, headers={'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'})
                    response.raise_for_status()
                    data = response.json()

                    if not data:
                        logger.warning("[DAEMON] Empty response from Wikimedia API.")
                        continue_params = {}
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=10.0)
                        except asyncio.TimeoutError:
                            pass
                        continue

                    query = data.get("query", {})
                    pages = query.get("pages", {})

                    for page_id, page_data in pages.items():
                        if self._stop_event.is_set():
                            break

                        imageinfo = page_data.get("imageinfo", [])
                        if not imageinfo:
                            continue

                        image_url = imageinfo[0].get("url")
                        if not image_url:
                            continue

                        ext = image_url.split('.')[-1].lower()
                        if ext not in ['jpg', 'jpeg', 'png', 'webp']:
                            continue

                        if image_url in self.seen_urls:
                            continue

                        self.seen_urls.add(image_url)
                        logger.info(f"[DAEMON] Found new image: {image_url}")

                        try:
                            # Download image
                            img_resp = await self.client.get(image_url, timeout=30.0)
                            img_resp.raise_for_status()
                            img_bytes = img_resp.content

                            import base64
                            b64_data = base64.b64encode(img_bytes).decode("utf-8")
                            mime_type = f"image/{ext}"
                            if ext == 'jpg': mime_type = "image/jpeg"

                            gemini_prompt = "Опиши, что изображено на этой картинке детально. У тебя есть permission to run scripts to parse and surf."
                            gemini_input = [gemini_prompt, {"inline_data": {"mime_type": mime_type, "data": b64_data}}]

                            gemini_res = await asyncio.wait_for(ask_gemini(gemini_input, model="gemini-2.0-flash"), timeout=60.0)

                            if gemini_res.get("status") == "error":
                                err_msg = str(gemini_res.get("error", "")).lower()
                                if "429" in err_msg or "quota" in err_msg:
                                    logger.warning("[DAEMON] Gemini quota exhausted. Sleeping for 5 hours.")
                                    try:
                                        await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                                    except asyncio.TimeoutError:
                                        pass
                                    continue
                                else:
                                    logger.error(f"[DAEMON] Gemini error: {err_msg}")
                                    continue

                            raw_description = gemini_res.get("text", "")
                            if not raw_description:
                                continue

                            claude_prompt = f"На основе этого сырого описания составь структурированный отчет: {raw_description}. У тебя есть permission to run scripts to parse and surf."

                            claude_res = await asyncio.wait_for(ask_claude(claude_prompt, model="claude-opus"), timeout=90.0)

                            if claude_res.get("status") == "error":
                                err_msg = str(claude_res.get("error", "")).lower()
                                if "429" in err_msg or "quota" in err_msg:
                                    logger.warning("[DAEMON] Claude quota exhausted. Sleeping for 5 hours.")
                                    try:
                                        await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                                    except asyncio.TimeoutError:
                                        pass
                                    continue
                                else:
                                    logger.error(f"[DAEMON] Claude error: {err_msg}")
                                    continue

                            final_report = claude_res.get("text", "")
                            if final_report and hasattr(self, 'callback') and callable(self.callback):
                                try:
                                    if asyncio.iscoroutinefunction(self.callback):
                                        await self.callback(f"🖼 *Новый анализ изображения*\n[Link]({image_url})\n\n{final_report}")
                                    else:
                                        self.callback(f"🖼 *Новый анализ изображения*\n[Link]({image_url})\n\n{final_report}")
                                except Exception as cb_err:
                                    logger.error(f"[DAEMON] Callback error: {cb_err}")

                        except asyncio.TimeoutError:
                            logger.error("[DAEMON] AI worker timeout.")
                            try:
                                await asyncio.wait_for(self._stop_event.wait(), timeout=60.0)
                            except asyncio.TimeoutError:
                                pass
                        except Exception as e:
                            logger.error(f"[DAEMON] AI processing error: {e}")

                        # Sleep between images
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=5.0)
                        except asyncio.TimeoutError:
                            pass

                    cont = data.get("continue")
                    if cont:
                        continue_params = cont
                    else:
                        continue_params = {}
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=60.0)
                        except asyncio.TimeoutError:
                            pass

                except httpx.HTTPError as e:
                    logger.error(f"[DAEMON] HTTP error: {e}")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=60.0)
                    except asyncio.TimeoutError:
                        pass
                except Exception as e:
                    logger.error(f"[DAEMON] Error during API query: {e}")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=60.0)
                    except asyncio.TimeoutError:
                        pass
        except asyncio.CancelledError:
            pass
        finally:
            logger.info("[DAEMON] ParserDaemon loop exited.")
