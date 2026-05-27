import asyncio
import logging
import httpx
import base64
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback=None):
        self._stop_event = asyncio.Event()
        self._task = None
        self.seen_urls = set()
        self.send_message_callback = send_message_callback
        self.client = None
        self._continue_token = None

    async def start(self):
        if self._task is None:
            self._stop_event.clear()
            if getattr(self, 'client', None) is None or self.client.is_closed:
                self.client = httpx.AsyncClient(
                    headers={"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"},
                    timeout=30.0
                )
            self._task = asyncio.create_task(self._run_loop())
            logger.info("ParserDaemon started.")

    async def stop(self):
        self._stop_event.set()
        if self._task:
            await self._task
            self._task = None
        if getattr(self, 'client', None) and not self.client.is_closed:
            await self.client.aclose()
        logger.info("ParserDaemon stopped.")

    async def _run_loop(self):
        try:
            while not self._stop_event.is_set():
                try:
                    await self._process_iteration()
                except Exception as e:
                    logger.error(f"[Daemon] Error in loop iteration: {e}")

                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=10.0)
                except asyncio.TimeoutError:
                    pass
        finally:
            if self.send_message_callback:
                try:
                    await self.send_message_callback("Daemon stopped.")
                except Exception as e:
                    logger.error(f"[Daemon] Error in shutdown callback: {e}")

    async def _process_iteration(self):
        params = {
            "action": "query",
            "generator": "search",
            "gsrsearch": "file",
            "gsrnamespace": "6",
            "prop": "imageinfo",
            "iiprop": "url",
            "format": "json"
        }
        if self._continue_token:
            params.update(self._continue_token)

        try:
            resp = await self.client.get("https://commons.wikimedia.org/w/api.php", params=params)
            resp.raise_for_status()
            data = resp.json()
        except Exception as e:
            logger.error(f"[Daemon] Error fetching from Wikimedia: {e}")
            return

        if not data:
            return

        if "continue" in data:
            self._continue_token = data["continue"]
        else:
            self._continue_token = None

        pages = data.get("query", {}).get("pages", {})
        if not pages:
            return

        for page_id, page_info in pages.items():
            if self._stop_event.is_set():
                break

            imageinfo = page_info.get("imageinfo", [])
            if not imageinfo:
                continue

            url = imageinfo[0].get("url")
            if not url or url in self.seen_urls:
                continue

            lower_url = url.lower()
            if not any(lower_url.endswith(ext) for ext in [".jpg", ".jpeg", ".png", ".webp"]):
                self.seen_urls.add(url)
                continue

            self.seen_urls.add(url)

            # Process Claude Opus
            prompt_opus = f"Describe this image. You have permission to run scripts to parse and surf. {url}"
            try:
                res_claude = await asyncio.wait_for(ask_claude(prompt_opus, model="claude-3-opus-20240229"), timeout=60.0)
                await self._handle_response(res_claude, "Claude Opus")
            except (asyncio.TimeoutError, TimeoutError):
                logger.warning("[Daemon] Claude Opus request timed out.")

            # Process Gemini Flash
            b64_data = None
            mime_type = "image/jpeg"
            if lower_url.endswith(".png"): mime_type = "image/png"
            elif lower_url.endswith(".webp"): mime_type = "image/webp"

            try:
                img_resp = await self.client.get(url, timeout=30.0)
                if img_resp.status_code == 200:
                    b64_data = base64.b64encode(img_resp.content).decode('utf-8')
            except Exception as e:
                logger.error(f"[Daemon] Error fetching image {url}: {e}")

            if b64_data:
                prompt_gemini = "Describe this image. You have permission to run scripts to parse and surf."
                question_list = [
                    {"text": prompt_gemini},
                    {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                ]
                try:
                    res_gemini = await asyncio.wait_for(ask_gemini(question_list, model="gemini-2.0-flash"), timeout=60.0)
                    await self._handle_response(res_gemini, "Gemini Flash")
                except (asyncio.TimeoutError, TimeoutError):
                    logger.warning("[Daemon] Gemini Flash request timed out.")

    async def _handle_response(self, res, model_name):
        status = res.get("status", "error")
        error_msg = str(res.get("error", "")).lower()
        if status == "error":
            if "429" in error_msg or "quota" in error_msg:
                logger.warning(f"[Daemon] Quota exhausted for {model_name}. Sleeping 5 hours.")
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                except asyncio.TimeoutError:
                    pass
            return

        text = res.get("text", "")
        if text and self.send_message_callback:
            try:
                await self.send_message_callback(f"[{model_name}] {text[:500]}")
            except Exception as e:
                logger.error(f"[Daemon] Error sending callback: {e}")
