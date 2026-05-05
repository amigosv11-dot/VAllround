import asyncio
import logging
import httpx
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None
        self._gsroffset = 0

    async def start(self):
        if self._task and not self._task.done():
            logger.info("ParserDaemon is already running.")
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._run_loop())
        logger.info("ParserDaemon started.")

    async def stop(self):
        self._stop_event.set()
        if self._task:
            await self._task
        logger.info("ParserDaemon stopped.")

    async def _safe_send_message(self, message):
        try:
            if self.send_message_callback:
                await self.send_message_callback(message)
        except Exception as e:
            logger.error(f"Failed to send message: {e}")

    async def _fetch_wiki_images(self):
        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "generator": "random",
            "grnnamespace": 6,
            "prop": "imageinfo",
            "iiprop": "url",
            "format": "json",
            "grnlimit": 10,
            "gsroffset": self._gsroffset
        }
        headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}
        images = []
        try:
            async with httpx.AsyncClient() as client:
                resp = await client.get(url, params=params, headers=headers)
                if resp.status_code == 200:
                    data = resp.json()
                    pages = data.get("query", {}).get("pages", {})
                    for page_id, page_info in pages.items():
                        imageinfo = page_info.get("imageinfo", [{}])[0]
                        image_url = imageinfo.get("url")
                        if image_url:
                            ext = image_url.split('.')[-1].lower()
                            if ext in ['jpg', 'jpeg', 'png', 'webp']:
                                images.append(image_url)
                    self._gsroffset += 10
        except Exception as e:
            logger.error(f"Error fetching wiki images: {e}")
        return images

    async def _run_loop(self):
        prompt = "Тебе дано разрешение на запуск скриптов. Спарси интересные новости или проведи серфинг по текущим задачам. Дай результат."
        while not self._stop_event.is_set():
            try:
                images = await self._fetch_wiki_images()
                img_context = f"\nНайденные картинки: {', '.join(images)}" if images else ""

                try:
                    claude_resp = await asyncio.wait_for(
                        ask_claude(question=prompt + img_context, model="claude-3-opus-20240229"),
                        timeout=300
                    )
                except asyncio.TimeoutError:
                    claude_resp = {"status": "error", "error": "Timeout"}

                if isinstance(claude_resp, str):
                    claude_resp = {"text": claude_resp, "status": "ok"}

                try:
                    gemini_resp = await asyncio.wait_for(
                        ask_gemini(question=prompt + img_context, model="gemini-2.0-flash"),
                        timeout=300
                    )
                except asyncio.TimeoutError:
                    gemini_resp = {"status": "error", "error": "Timeout"}

                if isinstance(gemini_resp, str):
                    gemini_resp = {"text": gemini_resp, "status": "ok"}

                claude_text = claude_resp.get("text", "") if claude_resp.get("status") == "ok" else f"Ошибка: {claude_resp.get('error')}"
                gemini_text = gemini_resp.get("text", "") if gemini_resp.get("status") == "ok" else f"Ошибка: {gemini_resp.get('error')}"

                message = f"🤖 **Claude Opus**:\n{claude_text}\n\n🧠 **Gemini Flash**:\n{gemini_text}"
                await self._safe_send_message(message)

                if "quota" in str(claude_resp.get("error", "")).lower() or "quota" in str(gemini_resp.get("error", "")).lower():
                    await self._safe_send_message("⚠️ Квота исчерпана. Засыпаю на 5 часов.")
                    logger.warning("Quota exhausted, sleeping for 5 hours.")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=18000)
                    except asyncio.TimeoutError:
                        pass
                else:
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=60)
                    except asyncio.TimeoutError:
                        pass

            except Exception as e:
                logger.error(f"Error in ParserDaemon loop: {e}")
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=60)
                except asyncio.TimeoutError:
                    pass
