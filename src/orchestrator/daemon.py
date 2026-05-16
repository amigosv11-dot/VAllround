import asyncio
import logging
import httpx
import base64
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback=None):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None
        self.client = None
        self.seen_urls = set()
        self.gsroffset = 0

    async def _send_msg(self, text):
        if self.send_message_callback:
            try:
                await self.send_message_callback(text)
            except Exception as e:
                logger.error(f"Callback error: {e}")

    async def start(self):
        if self._task is None:
            self._stop_event.clear()
            if getattr(self, 'client', None) is None or self.client.is_closed:
                self.client = httpx.AsyncClient(timeout=30.0)
            self._task = asyncio.create_task(self._run_loop())

    async def stop(self):
        if self._task is not None:
            self._stop_event.set()
            await self._task
            self._task = None
            if self.client and not self.client.is_closed:
                await self.client.aclose()

    async def _run_loop(self):
        try:
            await self._send_msg("🟢 ParserDaemon (Gemini & Claude) is starting...")
            while not self._stop_event.is_set():
                try:
                    await self._process_batch()
                except Exception as e:
                    logger.error(f"Loop error: {e}")
                    if "429" in str(e) or "quota" in str(e).lower():
                        await self._send_msg("⚠️ Quota exhausted, sleeping for 5 hours.")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                        except asyncio.TimeoutError:
                            pass
                    else:
                        await asyncio.sleep(60)
        except asyncio.CancelledError:
            logger.info("Daemon loop cancelled.")
        finally:
            await self._send_msg("🔴 ParserDaemon stopped.")

    async def _process_batch(self):
        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "generator": "search",
            "gsrsearch": "filetype:bitmap",
            "gsrnamespace": "6",
            "gsroffset": self.gsroffset,
            "gsrlimit": 10,
            "prop": "imageinfo",
            "iiprop": "url",
            "format": "json"
        }
        headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}

        response = await self.client.get(url, params=params, headers=headers)
        response.raise_for_status()
        data = response.json()

        pages = data.get("query", {}).get("pages", {})
        if not pages:
            self.gsroffset = 0
            await asyncio.sleep(60)
            return

        if "continue" in data:
            self.gsroffset = data["continue"].get("gsroffset", self.gsroffset + 10)
        else:
            self.gsroffset = 0

        for page_id, page in pages.items():
            if self._stop_event.is_set():
                break

            imageinfo = page.get("imageinfo", [])
            if not imageinfo:
                await asyncio.sleep(1)
                continue

            img_url = imageinfo[0].get("url")
            if not img_url or img_url in self.seen_urls:
                await asyncio.sleep(1)
                continue

            ext = img_url.lower().split(".")[-1]
            if ext not in ["jpg", "jpeg", "png", "webp"]:
                await asyncio.sleep(1)
                continue

            self.seen_urls.add(img_url)

            try:
                img_res = await self.client.get(img_url, headers=headers)
                img_res.raise_for_status()
                b64_data = base64.b64encode(img_res.content).decode("utf-8")
                mime_type = f"image/{ext}" if ext != "jpg" else "image/jpeg"

                gemini_contents = [
                    "Опиши это изображение максимально детально.",
                    {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                ]

                gemini_res = await asyncio.wait_for(ask_gemini(gemini_contents, model="gemini-2.0-flash"), timeout=300)

                gem_text = gemini_res if isinstance(gemini_res, str) else gemini_res.get("text", "")
                gem_err = gemini_res.get("error", "") if isinstance(gemini_res, dict) else ""

                if "429" in str(gemini_res) or "quota" in str(gemini_res).lower():
                    raise Exception("Quota exhausted (Gemini)")

                if not gem_text:
                    await asyncio.sleep(1)
                    continue

                claude_prompt = f"На основе этого описания напиши короткий интересный факт или историю: {gem_text}"
                claude_res = await asyncio.wait_for(ask_claude(claude_prompt, model="claude-3-opus-20240229"), timeout=300)

                cl_err = claude_res.get("error", "") if isinstance(claude_res, dict) else ""

                if "429" in str(claude_res) or "quota" in str(claude_res).lower():
                    raise Exception("Quota exhausted (Claude)")

            except asyncio.TimeoutError:
                logger.error("Model request timed out, restarting query next time")
            except Exception as e:
                if "quota" in str(e).lower() or "429" in str(e):
                    raise
                logger.error(f"Worker error: {e}")

            await asyncio.sleep(5)
