import asyncio
import logging
import base64
import httpx
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback):
        self.send_message = send_message_callback
        self._task = None
        self._stop_event = asyncio.Event()
        self.client = None

    async def start(self):
        if getattr(self, 'client', None) and self.client.is_closed:
            self.client = httpx.AsyncClient(timeout=30.0)
        elif self.client is None:
            self.client = httpx.AsyncClient(timeout=30.0)

        if self._task is None:
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run())
            logger.info("ParserDaemon started")

    async def stop(self):
        self._stop_event.set()
        if self._task is not None:
            try:
                await asyncio.wait_for(self._task, timeout=5.0)
            except asyncio.TimeoutError:
                pass
            self._task = None
            logger.info("ParserDaemon stopped")
        if self.client and not self.client.is_closed:
            await self.client.aclose()

    async def _run(self):
        seen_urls = set()
        continue_params = {}
        wiki_url = "https://commons.wikimedia.org/w/api.php"

        try:
            while not self._stop_event.is_set():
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

                headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}
                try:
                    resp = await self.client.get(wiki_url, params=params, headers=headers)
                    if resp.status_code != 200:
                        logger.error(f"Wikimedia API returned HTTP {resp.status_code}")
                        await self._safe_sleep(60)
                        continue

                    data = resp.json()
                except Exception as e:
                    logger.error(f"Error fetching from Wikimedia API: {e}")
                    await self._safe_sleep(60)
                    continue

                if not data:
                    logger.warning("Empty response from Wikimedia API.")
                    await self._safe_sleep(60)
                    continue

                pages = data.get("query", {}).get("pages", {})
                if not pages:
                    continue_params = {}
                    await self._safe_sleep(30)
                    continue

                for page_id, page_info in pages.items():
                    if self._stop_event.is_set():
                        break

                    imageinfo = page_info.get("imageinfo", [])
                    if not imageinfo:
                        continue
                    url = imageinfo[0].get("url")

                    if not url or url in seen_urls:
                        continue

                    ext = url.split('.')[-1].lower()
                    if ext not in ['jpg', 'jpeg', 'png', 'webp']:
                        continue

                    seen_urls.add(url)
                    logger.info(f"Processing image URL: {url}")

                    # Download image for Gemini
                    try:
                        img_resp = await self.client.get(url)
                        if img_resp.status_code != 200:
                            continue
                        img_bytes = img_resp.content
                    except Exception as e:
                        logger.error(f"Error downloading image {url}: {e}")
                        continue

                    b64_data = base64.b64encode(img_bytes).decode("utf-8")
                    mime_type = f"image/{ext if ext != 'jpg' else 'jpeg'}"
                    gemini_input = [
                        {"text": "Детально опиши окружение, ракурс и детали на этом фото из Бангладеш для постановки сцены, максимально приближенной к реальности."},
                        {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                    ]

                    try:
                        gemini_res = await asyncio.wait_for(ask_gemini(gemini_input, "gemini-2.0-flash"), timeout=60.0)
                        if self._check_quota_exhausted(gemini_res):
                            await self._handle_quota("Gemini")
                            continue
                    except asyncio.TimeoutError:
                        logger.error("Timeout connecting to Gemini.")
                        continue

                    gemini_text = gemini_res.get("text", "")

                    claude_prompt = f"Фото из Бангладеш (URL: {url}). Разрешение: permission to run scripts to parse and surf. Вот предварительное описание от Gemini: {gemini_text}. Подготовь финальный отчет: качественное описание окружения и ракурса для постановки сцены, максимально приближенной к реальности."
                    try:
                        claude_res = await asyncio.wait_for(ask_claude(claude_prompt, "claude-opus-4"), timeout=60.0)
                        if self._check_quota_exhausted(claude_res):
                            await self._handle_quota("Claude")
                            continue
                    except asyncio.TimeoutError:
                        logger.error("Timeout connecting to Claude.")
                        continue

                    claude_text = claude_res.get("text", "")

                    if claude_text:
                        msg = f"**Новое фото из Бангладеш**\n[Ссылка]({url})\n\n{claude_text}"
                        try:
                            await self.send_message(msg, parse_mode="Markdown")
                        except Exception:
                            await self.send_message(f"Новое фото из Бангладеш\nURL: {url}\n\n{claude_text}")

                    await self._safe_sleep(10)

                # Pagination
                cont_data = data.get("continue")
                if cont_data:
                    continue_params = cont_data
                else:
                    continue_params = {}
                    await self._safe_sleep(30)

                await self._safe_sleep(5)

        finally:
            logger.info("Daemon loop exited.")
            try:
                await self.send_message("Парсинг остановлен.")
            except Exception as e:
                logger.error(f"Failed to send stop message: {e}")

    def _check_quota_exhausted(self, res):
        status = res.get("status", "")
        error = res.get("error", "").lower()
        if status == "error" and ("429" in error or "quota" in error):
            return True
        return False

    async def _handle_quota(self, model_name):
        logger.warning(f"Quota exhausted for {model_name}. Sleeping for 5 hours.")
        try:
            await self.send_message(f"Квота исчерпана ({model_name}). Пауза 5 часов.")
        except Exception:
            pass
        await self._safe_sleep(5 * 3600)

    async def _safe_sleep(self, duration: float):
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=duration)
        except asyncio.TimeoutError:
            pass
