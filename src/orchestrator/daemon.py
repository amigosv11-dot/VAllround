import asyncio
import logging
import base64
import httpx
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude
from src.config.settings import TELEGRAM

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, callback_send_message=None, callback_send_photo=None):
        self.callback_send_message = callback_send_message
        self.callback_send_photo = callback_send_photo
        self._task = None
        self._stop_event = asyncio.Event()
        self.client = None
        self.seen_urls = set()

    async def start(self):
        if self._task is None:
            self._stop_event.clear()
            if getattr(self, 'client', None) is None or self.client.is_closed:
                self.client = httpx.AsyncClient(timeout=30.0)
            self._task = asyncio.create_task(self._run())
            logger.info("ParserDaemon started")
            if self.callback_send_message:
                await self.callback_send_message("🟢 ParserDaemon запущен. Начинаю поиск...")

    async def stop(self):
        if self._task is not None:
            self._stop_event.set()
            try:
                # Give the loop some time to shut down cooperatively
                await asyncio.wait_for(self._task, timeout=5.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                pass
            finally:
                self._task = None
                if getattr(self, 'client', None) and not self.client.is_closed:
                    await self.client.aclose()
                logger.info("ParserDaemon stopped")
                if self.callback_send_message:
                    await self.callback_send_message("🔴 ParserDaemon остановлен.")

    async def _handle_quota(self, msg: str):
        if "429" in msg or "quota" in msg.lower():
            logger.warning("Quota exhausted, sleeping for 5 hours")
            if self.callback_send_message:
                 await self.callback_send_message("⚠️ Исчерпана квота API, засыпаю на 5 часов...")
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
            except asyncio.TimeoutError:
                pass
            return True
        return False

    async def _run(self):
        try:
            # Wikimedia Commons API search loop
            continue_params = {}
            while not self._stop_event.is_set():
                url = "https://commons.wikimedia.org/w/api.php"
                params = {
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrsearch": "Bangladesh",
                    "gsrnamespace": "6",
                    "gsrlimit": "10",
                    "prop": "imageinfo",
                    "iiprop": "url",
                }
                params.update(continue_params)

                headers = {'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'}

                try:
                    resp = await self.client.get(url, params=params, headers=headers, timeout=30.0)
                    resp.raise_for_status()
                    data = resp.json()
                except Exception as e:
                    logger.error(f"Error fetching from Wikimedia API: {e}")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=60.0)
                    except asyncio.TimeoutError:
                        pass
                    continue

                if not data:
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=60.0)
                    except asyncio.TimeoutError:
                        pass
                    continue

                pages = data.get("query", {}).get("pages", {})

                for page_id, page_data in pages.items():
                    if self._stop_event.is_set():
                        break

                    imageinfo = page_data.get("imageinfo", [])
                    if not imageinfo:
                        continue

                    img_url = imageinfo[0].get("url")
                    if not img_url or img_url in self.seen_urls:
                        continue

                    # Validate extension
                    ext = img_url.split('.')[-1].lower()
                    if ext not in ['jpg', 'jpeg', 'png', 'webp']:
                        continue

                    self.seen_urls.add(img_url)

                    # Fetch image
                    try:
                        img_resp = await self.client.get(img_url, headers=headers, timeout=30.0)
                        img_resp.raise_for_status()
                        img_bytes = img_resp.content
                    except Exception as e:
                        logger.error(f"Error downloading image {img_url}: {e}")
                        continue

                    b64_data = base64.b64encode(img_bytes).decode('utf-8')
                    mime_type = f"image/{ext if ext != 'jpg' else 'jpeg'}"

                    # 1. Ask Gemini
                    prompt_gemini = "Опиши подробно это фото из Бангладеш, детали окружения для постановки сцены, максимально приближенной к реальности. (Разрешение: скрипт для парсинга и серфинга активен)"
                    gemini_contents = [
                        {"text": prompt_gemini},
                        {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                    ]
                    try:
                        # gemini 2.0 flash
                        gemini_res = await asyncio.wait_for(ask_gemini(gemini_contents, model="gemini-2.0-flash"), timeout=90.0)
                    except asyncio.TimeoutError:
                         logger.error("Gemini request timed out")
                         continue
                    except Exception as e:
                         logger.error(f"Gemini error: {e}")
                         if await self._handle_quota(str(e)):
                             break
                         continue

                    if gemini_res.get("status") == "error":
                        err_msg = gemini_res.get("error", "")
                        logger.error(f"Gemini error response: {err_msg}")
                        if await self._handle_quota(err_msg):
                            break
                        continue

                    raw_desc = gemini_res.get("text", "")
                    if not raw_desc:
                         continue

                    # 2. Ask Claude
                    prompt_claude = f"На основе сырого описания ИИ сгенерируй качественный, структурированный отчет об окружении для постановки сцены в Бангладеш. Сырое описание: {raw_desc}. (Разрешение: скрипт для парсинга и серфинга активен). Ссылка на фото: {img_url}"
                    try:
                        claude_res = await asyncio.wait_for(ask_claude(prompt_claude, model="claude-opus"), timeout=90.0)
                    except asyncio.TimeoutError:
                        logger.error("Claude request timed out")
                        continue
                    except Exception as e:
                        logger.error(f"Claude error: {e}")
                        if await self._handle_quota(str(e)):
                            break
                        continue

                    if claude_res.get("status") == "error":
                        err_msg = claude_res.get("error", "")
                        logger.error(f"Claude error response: {err_msg}")
                        if await self._handle_quota(err_msg):
                            break
                        continue

                    report = claude_res.get("text", "")
                    if not report:
                        continue

                    # Send result
                    if self.callback_send_photo:
                         try:
                             # Send the report as a caption to the photo. Max length is 1024, so if report is longer, send photo, then message.
                             if len(report) <= 1024:
                                 try:
                                     await self.callback_send_photo(photo=img_url, caption=report, parse_mode="Markdown")
                                 except Exception as e:
                                     logger.error(f"Telegram Markdown caption error: {e}")
                                     await self.callback_send_photo(photo=img_url, caption=report)
                             else:
                                 await self.callback_send_photo(photo=img_url)
                                 if self.callback_send_message:
                                     try:
                                         await self.callback_send_message(report, parse_mode="Markdown")
                                     except Exception as e:
                                         logger.error(f"Telegram Markdown msg error: {e}")
                                         await self.callback_send_message(report)
                         except Exception as e:
                             logger.error(f"Failed to send photo/report: {e}")
                             if self.callback_send_message:
                                  try:
                                      await self.callback_send_message(report)
                                  except Exception as e2:
                                      logger.error(f"Telegram fallback fail: {e2}")
                    elif self.callback_send_message:
                        try:
                            await self.callback_send_message(report, parse_mode="Markdown")
                        except Exception as e:
                            logger.error(f"Telegram Markdown error: {e}")
                            try:
                                await self.callback_send_message(report)
                            except Exception as fallback_err:
                                logger.error(f"Telegram fallback error: {fallback_err}")

                # Pagination
                if self._stop_event.is_set():
                    break

                continue_params = data.get("continue", {})
                if not continue_params:
                     logger.info("No more pages, restarting search from beginning.")
                     continue_params = {}

                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=10.0)
                except asyncio.TimeoutError:
                    pass

        except asyncio.CancelledError:
             logger.info("ParserDaemon task cancelled")
        except Exception as e:
            logger.error(f"ParserDaemon loop error: {e}")
        finally:
            if getattr(self, 'client', None) and not self.client.is_closed:
                await self.client.aclose()
