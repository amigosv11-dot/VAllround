import asyncio
import logging
import httpx
import base64
from typing import Callable, Any, Optional

from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, callback: Optional[Callable[[str], Any]] = None):
        self.callback = callback
        self._task: Optional[asyncio.Task] = None
        self._stop_event = asyncio.Event()
        self.seen_urls = set()

    async def start(self):
        if self._task is None:
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_loop())

    async def stop(self):
        if self._task is not None:
            self._stop_event.set()
            await self._task
            self._task = None

    async def _run_loop(self):
        try:
            client = httpx.AsyncClient(timeout=30.0)
            client.headers.update({"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"})
            self.client = client

            base_url = "https://commons.wikimedia.org/w/api.php"
            params = {
                "action": "query",
                "generator": "search",
                "gsrsearch": "Bangladesh",
                "gsrnamespace": "6",
                "prop": "imageinfo",
                "iiprop": "url",
                "format": "json"
            }

            while not self._stop_event.is_set():
                try:
                    resp = await self.client.get(base_url, params=params)
                    if resp.status_code != 200:
                        logger.error(f"[DAEMON] HTTP error: {resp.status_code}")
                        await asyncio.sleep(60)
                        continue

                    data = resp.json()
                    if not data:
                        logger.error("[DAEMON] Empty response from API")
                        await asyncio.sleep(60)
                        continue

                    pages = data.get("query", {}).get("pages", {})

                    for page_id, page_info in pages.items():
                        if self._stop_event.is_set():
                            break

                        imageinfo = page_info.get("imageinfo", [])
                        if not imageinfo:
                            continue

                        image_url = imageinfo[0].get("url")
                        if not image_url or image_url in self.seen_urls:
                            continue

                        ext = image_url.lower().split('.')[-1]
                        if ext not in ["jpg", "jpeg", "png", "webp"]:
                            self.seen_urls.add(image_url)
                            continue

                        try:
                            img_resp = await self.client.get(image_url)
                            if img_resp.status_code == 200:
                                b64_data = base64.b64encode(img_resp.content).decode("utf-8")
                                mime_type = f"image/{'jpeg' if ext in ['jpg', 'jpeg'] else ext}"

                                prompt = (
                                    "У тебя есть разрешение на выполнение скриптов для парсинга и серфинга (permission to run scripts to parse and surf). "
                                    "Опиши подробно окружение на этом фото из Бангладеш, чтобы можно было воссоздать максимально реалистичную сцену. "
                                    "Опиши детали, текстуры, свет, людей и объекты в кадре."
                                )

                                question = [
                                    {"text": prompt},
                                    {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                                ]

                                gemini_resp = await asyncio.wait_for(ask_gemini(question), timeout=60.0)

                                if gemini_resp.get("status") == "error":
                                    err_msg = str(gemini_resp.get("error", "")).lower()
                                    if "429" in err_msg or "quota" in err_msg:
                                        logger.warning("[DAEMON] Quota exceeded. Sleeping for 5 hours.")
                                        try:
                                            await asyncio.wait_for(self._stop_event.wait(), 18000)
                                        except asyncio.TimeoutError:
                                            pass
                                        continue
                                    else:
                                        logger.error(f"[DAEMON] Gemini API error: {err_msg}")

                                elif gemini_resp.get("status") == "ok":
                                    text_desc = gemini_resp.get("text")
                                    if text_desc and self.callback:
                                        try:
                                            await self.callback(f"🖼 Найдено фото Бангладеш:\nURL: {image_url}\n\nОписание:\n{text_desc}")
                                        except Exception as cb_exc:
                                            logger.error(f"[DAEMON] Callback error: {cb_exc}")

                                self.seen_urls.add(image_url)

                        except asyncio.TimeoutError:
                            logger.error(f"[DAEMON] Timeout requesting image or Gemini for {image_url}")
                        except Exception as e:
                            logger.error(f"[DAEMON] Error processing image {image_url}: {e}")

                        # Small delay between items
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), 10)
                        except asyncio.TimeoutError:
                            pass

                    # Pagination handling
                    if "continue" in data:
                        params.update(data["continue"])
                    else:
                        # Reset if pagination finishes, wait before restarting search
                        params = {k: v for k, v in params.items() if k not in ["continue", "gsroffset"]}
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), 3600)
                        except asyncio.TimeoutError:
                            pass

                except Exception as loop_e:
                    logger.error(f"[DAEMON] Loop error: {loop_e}")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), 60)
                    except asyncio.TimeoutError:
                        pass
        finally:
            if getattr(self, "client", None) and not self.client.is_closed:
                await self.client.aclose()
            if self.callback:
                try:
                    await self.callback("🔴 Парсинг остановлен.")
                except Exception as e:
                    logger.error(f"[DAEMON] Failed to send stop message: {e}")
