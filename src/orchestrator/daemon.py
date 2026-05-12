import asyncio
import logging
import httpx
from typing import Callable

from src.worker.claude_worker import ask_claude
from src.worker.vision import process_image_from_bytes

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback: Callable[[str], None]):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None
        self.seen_urls = set()

    def start(self):
        """Запуск демона в фоне."""
        if self._task is None:
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_loop())
            self._send_msg("🟢 Демон парсинга запущен.")
            logger.info("ParserDaemon started.")

    def stop(self):
        """Остановка демона."""
        if self._task is not None:
            self._stop_event.set()
            self._task.cancel()
            self._task = None
            self._send_msg("🔴 Демон парсинга остановлен.")
            logger.info("ParserDaemon stopped.")

    def _send_msg(self, msg: str):
        try:
            self.send_message_callback(msg)
        except Exception as e:
            logger.error(f"Ошибка при отправке сообщения в Telegram: {e}")

    async def _run_loop(self):
        try:
            offset = 0
            while not self._stop_event.is_set():
                # 1. Запрашиваем Wikimedia Commons
                url = "https://commons.wikimedia.org/w/api.php"
                params = {
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": "nature",  # Ищем что-то общее
                    "gsrnamespace": "6",    # Только файлы (File:)
                    "gsrlimit": "5",
                    "gsroffset": str(offset),
                    "prop": "imageinfo",
                    "iiprop": "url|mime",
                    "format": "json"
                }
                headers = {
                    "User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"
                }

                try:
                    async with httpx.AsyncClient(timeout=30.0) as client:
                        resp = await client.get(url, params=params, headers=headers)
                        resp.raise_for_status()
                        data = resp.json()
                except Exception as e:
                    logger.error(f"Ошибка Wikimedia API: {e}")
                    await asyncio.sleep(60) # Пауза перед ретраем
                    continue

                if "query" not in data or "pages" not in data["query"]:
                    logger.info("Нет результатов от Wikimedia, сброс смещения.")
                    offset = 0
                    await asyncio.sleep(10)
                    continue

                # Обновляем смещение для следующей пагинации
                offset += 5

                pages = data["query"]["pages"]
                for page_id, page_info in pages.items():
                    if self._stop_event.is_set():
                        break

                    if "imageinfo" not in page_info:
                        continue

                    image_info = page_info["imageinfo"][0]
                    file_url = image_info.get("url")
                    mime = image_info.get("mime", "")

                    if not file_url or file_url in self.seen_urls:
                        continue

                    if not (mime.startswith("image/jpeg") or mime.startswith("image/png") or mime.startswith("image/webp")):
                        continue

                    self.seen_urls.add(file_url)

                    # 2. Скачиваем изображение
                    try:
                        async with httpx.AsyncClient(timeout=30.0) as client:
                            img_resp = await client.get(file_url, headers=headers)
                            img_resp.raise_for_status()
                            image_bytes = img_resp.content
                    except Exception as e:
                        logger.error(f"Ошибка скачивания изображения {file_url}: {e}")
                        continue

                    logger.info(f"Обработка изображения: {file_url}")

                    # 3. Запросы к моделям
                    try:
                        # Opus: генерация промпта или описания на основе контекста (без самого изображения, т.к. Opus text-only)
                        opus_task = asyncio.wait_for(
                            ask_claude(
                                f"Сгенерируй креативное описание для изображения с темой: {page_info.get('title', 'Unknown')}",
                                model="claude-3-opus-20240229"
                            ),
                            timeout=300
                        )

                        # Gemini: обработка самого изображения
                        gemini_task = asyncio.wait_for(
                            process_image_from_bytes(image_bytes, mime_type=mime, prompt="Опиши это изображение детально и красиво."),
                            timeout=300
                        )

                        opus_res, gemini_res = await asyncio.gather(opus_task, gemini_task)

                        # Проверка на исчерпание квот
                        for res in [opus_res, gemini_res]:
                            if isinstance(res, dict) and res.get("status") == "error":
                                error_msg = str(res.get("error", "")).lower()
                                if "429" in error_msg or "quota" in error_msg:
                                    self._send_msg("⚠️ Квота исчерпана (429/Quota). Засыпаю на 5 часов...")
                                    logger.warning("Quota exhausted, sleeping for 5 hours.")
                                    try:
                                        await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                                    except asyncio.TimeoutError:
                                        pass
                                    if self._stop_event.is_set():
                                        return # Выходим из цикла если прервали сон
                                    self._send_msg("⏰ Проснулся после 5 часов паузы. Продолжаю парсинг.")
                                    break # Прерываем цикл по картинкам чтобы начать заново со свежими силами
                    except asyncio.TimeoutError:
                        logger.error("Таймаут запроса к модели.")
                        continue
                    except Exception as e:
                        logger.error(f"Ошибка при обращении к моделям: {e}")
                        continue

                # Небольшая пауза между страницами
                await asyncio.sleep(5)

        except asyncio.CancelledError:
            logger.info("Daemon loop cancelled.")
            raise
        finally:
            logger.info("Daemon loop exited.")
            self._task = None
