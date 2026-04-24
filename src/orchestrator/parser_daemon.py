import asyncio
import logging
import httpx
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini, VISION_MODEL

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback):
        self._stop_event = asyncio.Event()
        self.send_message = send_message_callback
        self.task = None
        self.gsroffset = 0

    def start(self):
        if self.task is None or self.task.done():
            self._stop_event.clear()
            self.task = asyncio.create_task(self._loop())
            return "✅ Парсер запущен."
        return "⚠️ Парсер уже работает."

    async def stop(self):
        self._stop_event.set()
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        return "🛑 Парсер остановлен."

    async def _loop(self):
        while not self._stop_event.is_set():
            try:
                await self._process_task()
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                break
            except Exception as e:
                error_msg = str(e).lower()
                logger.error(f"Error in parser daemon: {e}")
                if "quota" in error_msg or "429" in error_msg or "rate limit" in error_msg:
                    await self._chunked_send("⏳ Квоты исчерпаны. Сон 5 часов...")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                    except asyncio.TimeoutError:
                        pass
                else:
                    await asyncio.sleep(60)

    async def _process_task(self):
        query = "Bangladesh"
        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "generator": "search",
            "gsrsearch": query,
            "gsrnamespace": "6",
            "gsroffset": self.gsroffset,
            "gsrlimit": 5,
            "prop": "imageinfo",
            "iiprop": "url|extmetadata",
            "format": "json"
        }

        async with httpx.AsyncClient() as client:
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()

        if "query" not in data or "pages" not in data["query"]:
            self.gsroffset = 0
            return

        pages = data["query"]["pages"]
        self.gsroffset += 5

        images_info = []
        for page_id, page in pages.items():
            if "imageinfo" in page:
                info = page["imageinfo"][0]
                img_url = info.get("url")
                metadata = info.get("extmetadata", {})
                description = metadata.get("ImageDescription", {}).get("value", "Без описания")
                images_info.append(f"URL: {img_url}\nОписание: {description}")

        images_text = "\n\n".join(images_info)

        prompt = (
            "Тебе дано разрешение на запуск скриптов... "
            "Ты — агент добывающий качественные фото из Бангладеш с разных ракурсов "
            "и подробно описывающий окружение для постановки сцены максимально "
            "приближенной к реальности. Проанализируй следующие данные, выбери лучшие ракурсы "
            "и составь детальное описание сцены, атмосферы и окружения.\n\n"
            f"Фото и метаданные:\n{images_text}"
        )

        # Using wait_for to restart hanging model queries
        result = await asyncio.wait_for(
            ask_claude(prompt, model="claude-3-opus-20240229"),
            timeout=300
        )

        if result.get("status") == "ok":
            response_text = f"📷 Новые фото из Бангладеш\n\n{images_text}\n\n🤖 Анализ сцены:\n{result.get('text', '')}"
            await self._chunked_send(response_text)
        else:
            raise Exception(result.get("error", "Unknown error in model response"))

    async def _chunked_send(self, text):
        chunk_size = 4000
        for i in range(0, len(text), chunk_size):
            await self.send_message(text[i:i+chunk_size])
