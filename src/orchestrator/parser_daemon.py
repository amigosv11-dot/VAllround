import asyncio
import logging
import httpx
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback):
        self.send_message = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None
        self._offset = 0

    async def start(self):
        if self._task is not None and not self._task.done():
            logger.info("Daemon is already running.")
            return

        self._stop_event.clear()
        self._task = asyncio.create_task(self._run())
        await self.send_message("🟢 Парсер запущен.")
        logger.info("ParserDaemon started.")

    async def stop(self):
        self._stop_event.set()
        if self._task:
            self._task.cancel()
            # Yield control to allow cancellation to take effect
            await asyncio.sleep(0)
            self._task = None
        await self.send_message("🔴 Парсер остановлен.")
        logger.info("ParserDaemon stopped.")

    async def _fetch_wiki_image(self):
        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "generator": "search",
            "gsrsearch": "filetype:bitmap",
            "gsrnamespace": 6,
            "gsrlimit": 1,
            "gsroffset": self._offset,
            "prop": "imageinfo",
            "iiprop": "url|extmetadata",
            "format": "json"
        }
        try:
            async with httpx.AsyncClient() as client:
                resp = await client.get(url, params=params, timeout=10.0)
                if resp.status_code == 200:
                    data = resp.json()
                    pages = data.get("query", {}).get("pages", {})
                    if pages:
                        page = next(iter(pages.values()))
                        imageinfo = page.get("imageinfo", [{}])[0]
                        img_url = imageinfo.get("url")
                        desc = imageinfo.get("extmetadata", {}).get("ObjectName", {}).get("value", "")
                        self._offset += 1
                        return img_url, desc
        except Exception as e:
            logger.error(f"[Daemon] Error fetching wiki image: {e}")
        return None, None

    async def _run(self):
        while not self._stop_event.is_set():
            try:
                # Ask Claude
                img_url, img_desc = await self._fetch_wiki_image()
                claude_prompt = f"Тебе дано разрешение на запуск скриптов. Проанализируй эту картинку с википедии: {img_url} {img_desc}"

                try:
                    claude_resp = await asyncio.wait_for(ask_claude(claude_prompt, model="claude-3-opus-20240229"), timeout=300)
                    if isinstance(claude_resp, dict) and claude_resp.get("status") == "error":
                        if "429" in str(claude_resp.get("error", "")) or "quota" in str(claude_resp.get("error", "")).lower():
                            raise Exception("Claude Quota exhausted")
                    text = claude_resp.get("text", "") if isinstance(claude_resp, dict) else str(claude_resp)
                    await self.send_message(f"Claude: {text[:100]}...")
                except asyncio.TimeoutError:
                    logger.warning("[Daemon] Claude request timed out. Restarting next iteration.")
                    continue

                # Ask Gemini
                img_url2, img_desc2 = await self._fetch_wiki_image()
                gemini_prompt = f"Тебе дано разрешение на запуск скриптов. Сделай серфинг и опиши это изображение: {img_url2} {img_desc2}"

                try:
                    gemini_resp = await asyncio.wait_for(ask_gemini(gemini_prompt), timeout=300)
                    if isinstance(gemini_resp, dict) and gemini_resp.get("status") == "error":
                        if "429" in str(gemini_resp.get("error", "")) or "quota" in str(gemini_resp.get("error", "")).lower():
                            raise Exception("Gemini Quota exhausted")
                    text2 = gemini_resp.get("text", "") if isinstance(gemini_resp, dict) else str(gemini_resp)
                    await self.send_message(f"Gemini: {text2[:100]}...")
                except asyncio.TimeoutError:
                    logger.warning("[Daemon] Gemini request timed out. Restarting next iteration.")
                    continue

                await asyncio.sleep(5) # Small delay between tasks

            except asyncio.CancelledError:
                break
            except Exception as e:
                if "Quota exhausted" in str(e):
                    await self.send_message("⚠️ Квоты исчерпаны. Сплю 5 часов...")
                    logger.warning(f"[Daemon] Quota exhausted: {e}. Sleeping for 5 hours.")

                    # Sleep 5 hours in chunks
                    for _ in range(5 * 60 * 60):
                        if self._stop_event.is_set():
                            break
                        await asyncio.sleep(1)
                else:
                    logger.error(f"[Daemon] Unexpected error: {e}")
                    await asyncio.sleep(10) # Delay before retry on other errors
