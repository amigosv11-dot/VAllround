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
        self._stop_event.set()  # Initial state is stopped
        self._task = None
        self._gsroffset = 0

    async def start(self):
        if not self._stop_event.is_set():
            await self._send_chunked("Парсер уже запущен.")
            return

        self._stop_event.clear()
        self._task = asyncio.create_task(self._run_loop())
        await self._send_chunked("🟢 Парсер запущен.")

    async def stop(self):
        self._stop_event.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        await self._send_chunked("🔴 Парсер остановлен.")

    async def _send_chunked(self, text):
        chunk_size = 4000
        for i in range(0, len(text), chunk_size):
            await self.send_message_callback(text[i:i + chunk_size])

    async def _fetch_wikimedia_image(self):
        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": "filetype:bitmap",
            "gsrnamespace": "6",
            "gsrlimit": "1",
            "gsroffset": str(self._gsroffset),
            "prop": "imageinfo",
            "iiprop": "url|extmetadata"
        }
        headers = {
            "User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"
        }
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(url, params=params, headers=headers)
                data = resp.json()
                pages = data.get("query", {}).get("pages", {})
                if pages:
                    page = list(pages.values())[0]
                    imageinfo = page.get("imageinfo", [{}])[0]
                    self._gsroffset += 1
                    return imageinfo.get("url")
        except Exception as e:
            logger.error(f"Error fetching wikimedia image: {e}")
        return None

    async def _run_loop(self):
        while not self._stop_event.is_set():
            try:
                # 1. Fetch image
                image_url = await self._fetch_wikimedia_image()
                image_info = f" Ссылка на изображение: {image_url}" if image_url else ""

                prompt = (
                    f"Тебе дано разрешение на запуск скриптов. "
                    f"Спарси или посерфи данные по текущей задаче.{image_info}"
                )

                # 2. Ask Claude
                try:
                    claude_resp = await asyncio.wait_for(
                        ask_claude(prompt, model="claude-3-opus-20240229"),
                        timeout=300.0
                    )
                    claude_text = claude_resp.get("text", "") if isinstance(claude_resp, dict) else str(claude_resp)
                    if isinstance(claude_resp, dict) and claude_resp.get("status") == "error":
                        if "quota" in str(claude_resp.get("error", "")).lower() or "429" in str(claude_resp.get("error", "")):
                            await self._send_chunked("Квота Claude исчерпана. Сплю 5 часов.")
                            await asyncio.sleep(5 * 3600)
                            continue
                    await self._send_chunked(f"Claude: {claude_text}")
                except asyncio.TimeoutError:
                    logger.warning("Claude timeout. Restarting cycle.")
                    continue

                # 3. Ask Gemini
                try:
                    gemini_resp = await asyncio.wait_for(
                        ask_gemini(prompt, model="gemini-2.0-flash"),
                        timeout=300.0
                    )
                    gemini_text = gemini_resp.get("text", "") if isinstance(gemini_resp, dict) else str(gemini_resp)
                    if isinstance(gemini_resp, dict) and gemini_resp.get("status") == "error":
                        if "quota" in str(gemini_resp.get("error", "")).lower() or "429" in str(gemini_resp.get("error", "")):
                            await self._send_chunked("Квота Gemini исчерпана. Сплю 5 часов.")
                            await asyncio.sleep(5 * 3600)
                            continue
                    await self._send_chunked(f"Gemini: {gemini_text}")
                except asyncio.TimeoutError:
                    logger.warning("Gemini timeout. Restarting cycle.")
                    continue

                await asyncio.sleep(10) # Small delay between cycles

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error in parser daemon loop: {e}")
                await asyncio.sleep(60)
