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
        self.offset = 0

    async def start(self):
        """Запускает демон."""
        self._stop_event.clear()
        if not self._task or self._task.done():
            self._task = asyncio.create_task(self._run_loop())
            await self.send_message_callback("🟢 Демон запущен")

    async def stop(self):
        """Останавливает демон."""
        self._stop_event.set()
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        await self.send_message_callback("🔴 Демон остановлен")

    async def _fetch_wikimedia_image(self):
        """Получает изображение из Wikimedia Commons для супплементации заданий."""
        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "generator": "search",
            "gsrsearch": "filetype:bitmap",
            "gsrnamespace": "6",
            "gsrlimit": "1",
            "gsroffset": str(self.offset),
            "prop": "imageinfo",
            "iiprop": "url",
            "format": "json"
        }
        headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}
        try:
            async with httpx.AsyncClient() as client:
                resp = await client.get(url, params=params, headers=headers)
                if resp.status_code == 200:
                    data = resp.json()
                    pages = data.get("query", {}).get("pages", {})
                    if pages:
                        page = list(pages.values())[0]
                        imageinfo = page.get("imageinfo", [])
                        if imageinfo:
                            img_url = imageinfo[0].get("url")
                            self.offset += 1
                            return f"\nПосмотри на изображение (дополнительно): {img_url}"
        except Exception as e:
            logger.error(f"Error fetching image: {e}")
        return ""

    async def _run_loop(self):
        """Основной цикл парсинга и серфинга."""
        turn = 0
        while not self._stop_event.is_set():
            try:
                img_desc = await self._fetch_wikimedia_image()
                prompt = (
                    "Тебе дано разрешение на запуск скриптов, парсинг и серфинг. "
                    "Проанализируй текущие тренды или найди интересную информацию. "
                    f"{img_desc}"
                )

                if turn % 2 == 0:
                    await self.send_message_callback("⏳ Claude (opus) начинает парсинг...")
                    response = await asyncio.wait_for(
                        ask_claude(prompt, model="claude-3-opus-20240229"),
                        timeout=300
                    )
                else:
                    await self.send_message_callback("⏳ Gemini (flash) начинает парсинг...")
                    response = await asyncio.wait_for(
                        ask_gemini(prompt, model="gemini-2.0-flash"),
                        timeout=300
                    )

                if isinstance(response, dict) and response.get("status") == "error":
                    await self.send_message_callback(f"⚠️ Ошибка или квота: {response.get('error')}. Сплю 5 часов.")
                    await asyncio.sleep(5 * 3600)
                    continue

                text_response = response.get("text", str(response)) if isinstance(response, dict) else str(response)
                await self.send_message_callback(f"✅ Результат:\n{text_response[:2000]}...") # Chunked in callback later

                turn += 1
                await asyncio.sleep(10) # Small pause between tasks

            except asyncio.TimeoutError:
                await self.send_message_callback("⚠️ Зависание, таймаут! Перезапуск...")
                await asyncio.sleep(5)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error in parsing loop: {e}")
                try:
                    await self.send_message_callback(f"⚠️ Критическая ошибка: {e}. Сплю 5 часов.")
                except Exception as callback_err:
                    logger.error(f"Callback error: {callback_err}")
                await asyncio.sleep(5 * 3600)
