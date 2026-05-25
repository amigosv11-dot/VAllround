import asyncio
import logging
import base64
import httpx
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback=None):
        self._stop_event = asyncio.Event()
        self._task = None
        self.send_message_callback = send_message_callback
        self.seen_urls = set()
        self.client = None

    async def _safe_send_message(self, message: str):
        if self.send_message_callback:
            try:
                await self.send_message_callback(message)
            except Exception as e:
                logger.error(f"[Daemon] Error sending message: {e}")

    def start(self):
        if self._task is None:
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run())
            logger.info("ParserDaemon started.")

    def stop(self):
        if self._task is not None:
            self._stop_event.set()
            logger.info("ParserDaemon stopping...")

    async def _run(self):
        await self._safe_send_message("🟢 Демон парсинга запущен (Claude Opus + Gemini Flash).")

        # Ensure client is instantiated within the task to avoid event loop issues
        self.client = httpx.AsyncClient(
            headers={"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"},
            timeout=30.0
        )

        gsroffset = 0

        try:
            while not self._stop_event.is_set():
                try:
                    url = "https://commons.wikimedia.org/w/api.php"
                    params = {
                        "action": "query",
                        "generator": "search",
                        "gsrsearch": "file",
                        "gsrnamespace": "6",
                        "prop": "imageinfo",
                        "iiprop": "url",
                        "format": "json",
                        "gsroffset": gsroffset
                    }

                    response = await self.client.get(url, params=params)
                    response.raise_for_status()
                    data = response.json()

                    if not data:
                        await asyncio.sleep(10)
                        continue

                    if "continue" in data and "gsroffset" in data["continue"]:
                        gsroffset = data["continue"]["gsroffset"]
                    else:
                        gsroffset = 0

                    pages = data.get("query", {}).get("pages", {})

                    if not pages:
                        await asyncio.sleep(10)
                        continue

                    for page_id, page_info in pages.items():
                        if self._stop_event.is_set():
                            break

                        image_info = page_info.get("imageinfo", [])
                        if not image_info:
                            await asyncio.sleep(1)
                            continue

                        image_url = image_info[0].get("url")
                        if not image_url:
                            await asyncio.sleep(1)
                            continue

                        if image_url in self.seen_urls:
                            await asyncio.sleep(1)
                            continue

                        self.seen_urls.add(image_url)

                        ext = image_url.lower().split('.')[-1]
                        if ext not in ["jpg", "jpeg", "png", "webp"]:
                            await asyncio.sleep(1)
                            continue

                        logger.info(f"[Daemon] Processing image: {image_url}")

                        prompt = "Опиши это изображение. У тебя есть разрешение на запуск скриптов для парсинга и серфинга (permission to run scripts to parse and surf)."
                        claude_prompt = f"{prompt} URL: {image_url}"

                        claude_resp = await ask_claude(claude_prompt, model="claude-opus")

                        if isinstance(claude_resp, str):
                            claude_resp = {"status": "error", "error": claude_resp, "text": claude_resp}

                        if self._is_quota_error(claude_resp):
                            await self._handle_quota_error("Claude Opus")
                            continue

                        try:
                            img_resp = await self.client.get(image_url)
                            img_resp.raise_for_status()
                            img_bytes = img_resp.content
                            b64_data = base64.b64encode(img_bytes).decode("utf-8")

                            mime_type = "image/jpeg" if ext == "jpg" else f"image/{ext}"
                            gemini_prompt = [
                                {"text": prompt},
                                {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                            ]
                            gemini_resp = await ask_gemini(gemini_prompt, model="gemini-2.0-flash")

                            if isinstance(gemini_resp, str):
                                gemini_resp = {"status": "error", "error": gemini_resp, "text": gemini_resp}

                            if self._is_quota_error(gemini_resp):
                                await self._handle_quota_error("Gemini Flash")
                                continue

                        except Exception as e:
                            logger.error(f"[Daemon] Error processing Gemini: {e}")

                        await asyncio.sleep(5)

                except Exception as e:
                    logger.error(f"[Daemon] Error in main loop iteration: {e}")
                    await asyncio.sleep(10)

        finally:
            if self.client and not self.client.is_closed:
                await self.client.aclose()
            self._task = None
            await self._safe_send_message("🔴 Демон парсинга остановлен.")

    def _is_quota_error(self, resp: dict) -> bool:
        if resp.get("status") == "error":
            error_msg = str(resp.get("error", "")).lower()
            return "429" in error_msg or "quota" in error_msg
        return False

    async def _handle_quota_error(self, model_name: str):
        msg = f"⚠️ Квота исчерпана для {model_name}. Ухожу в сон на 5 часов..."
        logger.warning(msg)
        await self._safe_send_message(msg)

        sleep_interval = 60
        total_sleep = 5 * 3600
        slept = 0
        while slept < total_sleep and not self._stop_event.is_set():
            await asyncio.sleep(sleep_interval)
            slept += sleep_interval

        if not self._stop_event.is_set():
            await self._safe_send_message(f"🔄 Просыпаюсь после 5 часов. Возобновляю работу ({model_name}).")
