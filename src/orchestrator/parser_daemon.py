import asyncio
import logging
import httpx
from typing import Callable, Awaitable
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_cb: Callable[[str], Awaitable[None]]):
        self.send_message = send_message_cb
        self._stop_event = asyncio.Event()
        self._task = None
        self.quota_exhausted = False
        self.gsroffset = 0

    async def start(self):
        if self._task and not self._task.done():
            logger.warning("ParserDaemon already running.")
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._run_loop())
        logger.info("ParserDaemon started.")

    async def stop(self):
        if not self._task:
            return
        self._stop_event.set()
        await self._task
        self._task = None
        logger.info("ParserDaemon stopped.")

    async def _fetch_wikimedia_image(self):
        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": "Bangladesh",
            "gsrnamespace": 6,
            "gsrlimit": 1,
            "prop": "imageinfo",
            "iiprop": "url|extmetadata",
            "gsroffset": self.gsroffset
        }
        headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}
        try:
            async with httpx.AsyncClient(follow_redirects=True, headers=headers) as client:
                resp = await client.get(url, params=params)
                if resp.status_code == 200:
                    data = resp.json()
                    pages = data.get("query", {}).get("pages", {})
                    if pages:
                        page = list(pages.values())[0]
                        imageinfo = page.get("imageinfo", [{}])[0]
                        img_url = imageinfo.get("url", "")
                        ext_meta = imageinfo.get("extmetadata", {})
                        desc = ext_meta.get("ImageDescription", {}).get("value", "")
                        # Increment offset based on continue data if present, or manually
                        continue_data = data.get("continue", {})
                        if "gsroffset" in continue_data:
                            self.gsroffset = continue_data["gsroffset"]
                        else:
                            self.gsroffset += 1
                        return img_url, desc
        except Exception as e:
            logger.error(f"Error fetching from Wikimedia: {e}")
        return None, None

    async def _run_loop(self):
        while not self._stop_event.is_set():
            if self.quota_exhausted:
                await self.send_message("Квоты исчерпаны. Ожидание 5 часов...")
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                except asyncio.TimeoutError:
                    self.quota_exhausted = False
                continue

            # Fetch image
            img_url, img_desc = await self._fetch_wikimedia_image()
            if not img_url:
                await asyncio.sleep(10)
                continue

            prompt = (
                "Тебе дано разрешение на запуск скриптов...\n"
                "Выступи в роли агента, добывающего качественные фото из Бангладеш с разных ракурсов "
                "и подробно описывающего окружение для постановки сцены максимально приближенной к реальности.\n"
                f"Опиши следующую фотографию и её окружение: {img_url}\n"
                f"Дополнительное описание: {img_desc}"
            )

            results = []

            # Ask Claude
            try:
                await self.send_message("Запрос к Claude...")
                claude_resp = await asyncio.wait_for(
                    ask_claude(prompt, model="claude-3-opus-20240229"),
                    timeout=300
                )
                if isinstance(claude_resp, str):
                    text = claude_resp
                else:
                    text = claude_resp.get("text", str(claude_resp))
                results.append(f"Claude-3-Opus:\n{text}")
            except asyncio.TimeoutError:
                results.append("Claude: Timeout")
            except Exception as e:
                if "quota" in str(e).lower() or "429" in str(e):
                    self.quota_exhausted = True
                results.append(f"Claude error: {e}")

            # Ask Gemini
            try:
                await self.send_message("Запрос к Gemini...")
                gemini_resp = await asyncio.wait_for(
                    ask_gemini(prompt, model="gemini-2.0-flash"),
                    timeout=300
                )
                if isinstance(gemini_resp, str):
                    text = gemini_resp
                else:
                    text = gemini_resp.get("text", str(gemini_resp))
                results.append(f"Gemini-2.0-Flash:\n{text}")
            except asyncio.TimeoutError:
                results.append("Gemini: Timeout")
            except Exception as e:
                if "quota" in str(e).lower() or "429" in str(e):
                    self.quota_exhausted = True
                results.append(f"Gemini error: {e}")

            full_result = "\n\n---\n\n".join(results)

            # Send result in chunks
            max_len = 4000
            for i in range(0, len(full_result), max_len):
                await self.send_message(full_result[i:i+max_len])

            # Sleep between requests to avoid spamming
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=60)
            except asyncio.TimeoutError:
                pass
