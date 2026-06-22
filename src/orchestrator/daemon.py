import asyncio
import logging
import httpx
import base64
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_cb, send_photo_cb):
        self.send_message_cb = send_message_cb
        self.send_photo_cb = send_photo_cb
        self._task = None
        self._stop_event = asyncio.Event()
        self.client = None
        self.seen_urls = set()

    async def start(self):
        if self._task and not self._task.done():
            logger.warning("[DAEMON] Уже запущен!")
            return

        self._stop_event.clear()

        if not getattr(self, 'client', None) or self.client.is_closed:
            self.client = httpx.AsyncClient(timeout=30.0)

        self._task = asyncio.create_task(self._run_loop())
        logger.info("[DAEMON] Запущен.")

    async def stop(self):
        if not self._task or self._task.done():
            logger.warning("[DAEMON] Не запущен или уже остановлен!")
            return

        logger.info("[DAEMON] Остановка...")
        self._stop_event.set()
        await self._task

        if getattr(self, 'client', None) and not self.client.is_closed:
            await self.client.aclose()

        logger.info("[DAEMON] Остановлен.")

    async def _interruptible_sleep(self, duration: float):
        interval = 0.5
        slept = 0.0
        while slept < duration:
            if self._stop_event.is_set():
                break
            await asyncio.sleep(interval)
            slept += interval

    async def _run_loop(self):
        api_url = "https://commons.wikimedia.org/w/api.php"
        headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}
        continue_params = {}

        try:
            while not self._stop_event.is_set():
                params = {
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrsearch": "Bangladesh",
                    "gsrnamespace": "6",
                    "gsrlimit": "1",
                    "prop": "imageinfo",
                    "iiprop": "url"
                }
                params.update(continue_params)

                try:
                    resp = await self.client.get(api_url, params=params, headers=headers)
                    if resp.status_code == 429:
                        logger.warning("[DAEMON] Квота Wikimedia (429)! Спим 5 часов...")
                        await self._interruptible_sleep(5 * 3600)
                        continue

                    data = resp.json()

                    if not data:
                        logger.warning("[DAEMON] Пустой ответ от API.")
                        await self._interruptible_sleep(5.0)
                        continue

                    pages = data.get("query", {}).get("pages", {})
                    if not pages:
                        logger.info("[DAEMON] Больше нет результатов. Сброс.")
                        continue_params = {}
                        await self._interruptible_sleep(5.0)
                        continue

                    for page_id, page_info in pages.items():
                        imageinfo = page_info.get("imageinfo", [])
                        if not imageinfo:
                            continue

                        img_url = imageinfo[0].get("url")
                        if not img_url or img_url in self.seen_urls:
                            continue

                        self.seen_urls.add(img_url)

                        # Загрузка изображения в память
                        img_resp = await self.client.get(img_url, headers=headers)
                        if img_resp.status_code == 200:
                            img_bytes = img_resp.content
                            logger.info(f"[DAEMON] Скачано фото: {img_url}")

                            mime_type = "image/jpeg"
                            if img_url.lower().endswith(".png"):
                                mime_type = "image/png"

                            b64_data = base64.b64encode(img_bytes).decode("utf-8")

                            vision_prompt = (
                                "Опиши подробно, что изображено на фото. "
                                "Уделяй внимание деталям окружения, объектам, людям."
                            )

                            gemini_payload = [
                                vision_prompt,
                                {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                            ]

                            try:
                                gemini_res = await asyncio.wait_for(
                                    ask_gemini(gemini_payload, model="gemini-2.0-flash"),
                                    timeout=45.0
                                )
                                gemini_text = gemini_res.get("text", "")

                                if gemini_text:
                                    claude_prompt = (
                                        f"Ниже приведено сырое описание фото от AI-зрения:\n{gemini_text}\n\n"
                                        "Создай на его основе подробный отчет о сцене в Бангладеш для "
                                        "режиссера постановщика. Опиши атмосферу и детали окружения. "
                                        "Разрешено использовать скрипты для парсинга и серфинга. "
                                        f"Также учти оригинальный URL: {img_url}"
                                    )

                                    claude_res = await asyncio.wait_for(
                                        ask_claude(claude_prompt, model="claude-opus"),
                                        timeout=45.0
                                    )
                                    claude_text = claude_res.get("text", "")

                                    if claude_text:
                                        try:
                                            await self.send_photo_cb(img_bytes)
                                            try:
                                                await self.send_message_cb(claude_text, parse_mode="Markdown")
                                            except Exception:
                                                await self.send_message_cb(claude_text)
                                        except Exception as e:
                                            logger.error(f"[DAEMON] Ошибка отправки: {e}")

                            except TimeoutError:
                                logger.warning("[DAEMON] AI Timeout!")
                            except Exception as e:
                                logger.error(f"[DAEMON] Ошибка AI: {e}")

                    cont_data = data.get("continue")
                    if cont_data:
                        continue_params = cont_data
                    else:
                        continue_params = {}

                except Exception as e:
                    logger.error(f"[DAEMON] Ошибка запроса: {e}")

                await self._interruptible_sleep(10.0)

        except Exception as e:
            logger.error(f"[DAEMON] Критическая ошибка в цикле: {e}")
        finally:
            logger.info("[DAEMON] Цикл завершен.")
