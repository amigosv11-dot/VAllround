import asyncio
import logging
import httpx
import base64
import mimetypes
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, application):
        self.application = application
        self.is_running = False
        self._task = None
        self.client = None

    async def start(self):
        if self.is_running:
            return
        self.is_running = True
        self.client = httpx.AsyncClient(timeout=30.0)
        self._task = asyncio.create_task(self._run_loop())
        logger.info("[DAEMON] Started.")

    async def stop(self):
        if not self.is_running:
            return
        self.is_running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        if self.client:
            await self.client.aclose()
        logger.info("[DAEMON] Stopped.")

    async def _sleep(self, seconds: float):
        end = asyncio.get_event_loop().time() + seconds
        while self.is_running and asyncio.get_event_loop().time() < end:
            await asyncio.sleep(0.5)

    async def _send_to_telegram(self, url: str, report: str):
        from src.config.settings import TELEGRAM
        chat_id = TELEGRAM.get("chat_id")
        if not chat_id:
            return

        try:
            await self.application.bot.send_photo(
                chat_id=chat_id,
                photo=url
            )
        except Exception as e:
            logger.error(f"[DAEMON] Failed to send photo {url}: {e}")
            # Continue execution to send the text report anyway

        chunk_size = 4000
        chunks = [report[i:i+chunk_size] for i in range(0, len(report), chunk_size)]

        for chunk in chunks:
            try:
                await self.application.bot.send_message(
                    chat_id=chat_id,
                    text=chunk,
                    parse_mode="Markdown"
                )
            except Exception:
                try:
                    await self.application.bot.send_message(
                        chat_id=chat_id,
                        text=chunk
                    )
                except Exception as e:
                    logger.error(f"[DAEMON] Failed to send report chunk: {e}")

    async def _run_loop(self):
        continue_params = {}
        headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}
        seen_urls = set()

        while self.is_running:
            try:
                params = {
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": "Bangladesh high quality",
                    "gsrnamespace": "6",
                    "prop": "imageinfo",
                    "iiprop": "url",
                    "format": "json",
                    "gsrlimit": 10
                }
                params.update(continue_params)

                resp = await self.client.get(
                    "https://commons.wikimedia.org/w/api.php",
                    params=params,
                    headers=headers
                )

                if resp.status_code == 429 or "quota" in resp.text.lower():
                    logger.warning("[DAEMON] Quota exhausted. Sleeping for 5 hours.")
                    await self._sleep(5 * 3600)
                    continue

                resp.raise_for_status()
                data = resp.json()

                if not data:
                    logger.error("[DAEMON] Empty response.")
                    await self._sleep(60)
                    continue

                pages = data.get("query", {}).get("pages", {})
                for page_id, page_info in pages.items():
                    if not self.is_running:
                        break

                    image_info = page_info.get("imageinfo", [])
                    if not image_info:
                        continue

                    url = image_info[0].get("url")
                    if not url or url in seen_urls:
                        continue

                    seen_urls.add(url)

                    # Download image
                    try:
                        img_resp = await self.client.get(url, timeout=30.0)
                        img_resp.raise_for_status()
                    except Exception as e:
                        logger.error(f"[DAEMON] Failed to download {url}: {e}")
                        continue

                    mime_type, _ = mimetypes.guess_type(url)
                    if not mime_type:
                        mime_type = "image/jpeg"

                    b64_data = base64.b64encode(img_resp.content).decode('utf-8')

                    gemini_prompt = (
                        "Опиши подробно, что изображено на этом фото из Бангладеш, "
                        "включая окружение, освещение, текстуры, объекты и людей "
                        "для постановки сцены максимально приближенной к реальности. "
                        "У меня есть разрешение (permission to run scripts to parse and surf) "
                        "на анализ этих данных."
                    )

                    try:
                        gemini_res = await asyncio.wait_for(
                            ask_gemini([gemini_prompt, {"inline_data": {"mime_type": mime_type, "data": b64_data}}], model="gemini-2.0-flash"),
                            timeout=60.0
                        )
                    except asyncio.TimeoutError:
                        logger.error(f"[DAEMON] Gemini timeout for {url}")
                        continue

                    raw_desc = gemini_res.get("text", "")
                    if not raw_desc:
                        continue

                    claude_prompt = (
                        f"Используя это черновое описание фото из Бангладеш:\n{raw_desc}\n\n"
                        "Сформируй качественный, структурированный отчет об окружении для постановки сцены. "
                        "У меня есть разрешение (permission to run scripts to parse and surf) на это действие. "
                        f"Оригинальный URL: {url}"
                    )

                    try:
                        claude_res = await asyncio.wait_for(
                            ask_claude(claude_prompt, model="claude-opus"),
                            timeout=90.0
                        )
                    except asyncio.TimeoutError:
                        logger.error(f"[DAEMON] Claude timeout for {url}")
                        continue

                    final_report = claude_res.get("text", "")
                    if final_report:
                        await self._send_to_telegram(url, final_report)

                if "continue" in data:
                    continue_params = data["continue"]
                    await self._sleep(5)
                else:
                    logger.info("[DAEMON] Pagination ended. Resetting.")
                    continue_params = {}
                    await self._sleep(60)

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"[DAEMON] Error: {e}")
                await self._sleep(60)
