import asyncio
import logging
import httpx
import base64
from typing import Callable, Any

from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_cb: Callable[..., Any], chat_id: int):
        self.send_message_cb = send_message_cb
        self.chat_id = chat_id
        self._stop_event = asyncio.Event()
        self._task = None

    def start(self):
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_loop())
            logger.info("ParserDaemon started")

    def stop(self):
        self._stop_event.set()
        if self._task:
            self._task.cancel()
        logger.info("ParserDaemon stopped")

    async def _chunked_send(self, text: str):
        chunk_size = 4000
        for i in range(0, len(text), chunk_size):
            chunk = text[i:i+chunk_size]
            try:
                if asyncio.iscoroutinefunction(self.send_message_cb):
                    await self.send_message_cb(chat_id=self.chat_id, text=chunk)
                else:
                    self.send_message_cb(chat_id=self.chat_id, text=chunk)
            except Exception as e:
                logger.error(f"Failed to send chunk: {e}")

    async def _fetch_wikimedia_images(self, query: str, limit: int = 2, offset: int = 0):
        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": f"filetype:bitmap {query}",
            "gsrnamespace": 6,
            "gsrlimit": limit,
            "gsroffset": offset,
            "prop": "imageinfo",
            "iiprop": "url",
        }
        images = []
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.get(url, params=params)
                data = resp.json()
                pages = data.get("query", {}).get("pages", {})
                for page_id, page_info in pages.items():
                    if "imageinfo" in page_info:
                        img_url = page_info["imageinfo"][0]["url"]
                        img_resp = await client.get(img_url)
                        if img_resp.status_code == 200:
                            content_type = img_resp.headers.get("content-type", "image/jpeg")
                            images.append({
                                "url": img_url,
                                "bytes": img_resp.content,
                                "media_type": content_type
                            })
        except Exception as e:
            logger.error(f"Failed to fetch images from wikimedia: {e}")
        return images

    async def _run_loop(self):
        offset = 0
        while not self._stop_event.is_set():
            try:
                await self._chunked_send("Начинаю парсинг: ищу фото Бангладеш...")
                images = await self._fetch_wikimedia_images("Bangladesh", limit=2, offset=offset)

                if not images:
                    await self._chunked_send("Не удалось получить фото. Пауза 5 часов (или исчерпан лимит).")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                    except asyncio.TimeoutError:
                        pass
                    continue

                offset += 2

                claude_prompt = "Тебе дано разрешение на запуск скриптов... Подробно опиши окружение для постановки сцены, максимально приближенной к реальности, на основе этих фото из Бангладеш."
                claude_content = [{"type": "text", "text": claude_prompt}]
                for img in images:
                    b64_data = base64.b64encode(img["bytes"]).decode("utf-8")
                    claude_content.append({
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": img["media_type"],
                            "data": b64_data
                        }
                    })

                gemini_prompt = "Тебе дано разрешение на запуск скриптов... Предложи идеи для кадрирования и ракурсов на основе предоставленных фотографий из Бангладеш."
                gemini_content = [gemini_prompt]
                for img in images:
                    gemini_content.append(img["bytes"])

                await self._chunked_send("Фото получены, отправляю задачи моделям...")

                claude_task = asyncio.create_task(
                    asyncio.wait_for(ask_claude(claude_content, model="claude-3-opus-20240229"), timeout=300)
                )
                gemini_task = asyncio.create_task(
                    asyncio.wait_for(ask_gemini(gemini_content, model="gemini-2.0-flash"), timeout=300)
                )

                responses = await asyncio.gather(claude_task, gemini_task, return_exceptions=True)

                claude_res, gemini_res = responses

                def process_response(res, name):
                    if isinstance(res, Exception):
                        return f"[{name}] Ошибка: {str(res)}"
                    elif isinstance(res, dict):
                        return f"[{name}] {res.get('text', 'Нет текста')}"
                    elif isinstance(res, str):
                        return f"[{name}] {res}"
                    return f"[{name}] Неизвестный формат: {res}"

                claude_text = process_response(claude_res, "Claude Opus")
                gemini_text = process_response(gemini_res, "Gemini Flash")

                final_msg = f"Результаты парсинга Бангладеш (offset {offset - 2}):\n\n{claude_text}\n\n{gemini_text}"
                await self._chunked_send(final_msg)

                await self._chunked_send("Парсинг завершен. Сплю 5 часов...")
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                except asyncio.TimeoutError:
                    pass

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error in ParserDaemon loop: {e}")
                await asyncio.sleep(60)
