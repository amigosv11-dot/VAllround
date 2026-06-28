import asyncio
import logging
import httpx
import base64

from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, bot, chat_id: int):
        self.bot = bot
        self.chat_id = chat_id
        self.client = None
        self._stop_event = asyncio.Event()
        self._task = None
        self.seen_urls = set()

    async def start(self):
        logger.info("[DAEMON] Запуск ParserDaemon...")
        self.client = httpx.AsyncClient(timeout=30.0)
        self._stop_event.clear()
        self._task = asyncio.create_task(self._run())

    async def stop(self):
        logger.info("[DAEMON] Остановка ParserDaemon...")
        self._stop_event.set()
        if self._task:
            await self._task
        if self.client:
            await self.client.aclose()

    async def _interruptible_sleep(self, duration: float):
        """Прерываемый sleep, который проверяет _stop_event каждые 0.5с."""
        elapsed = 0.0
        while elapsed < duration and not self._stop_event.is_set():
            await asyncio.sleep(0.5)
            elapsed += 0.5

    async def _run(self):
        logger.info("[DAEMON] Цикл _run запущен.")
        api_url = "https://commons.wikimedia.org/w/api.php"
        headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}
        continue_params = {}

        while not self._stop_event.is_set():
            params = {
                "action": "query",
                "generator": "random",
                "grnnamespace": "6",
                "prop": "imageinfo",
                "iiprop": "url",
                "format": "json"
            }
            params.update(continue_params)

            try:
                resp = await self.client.get(api_url, params=params, headers=headers)
                if resp.status_code != 200:
                    logger.error(f"[DAEMON] HTTP {resp.status_code}: {resp.text[:200]}")
                    await self._interruptible_sleep(60.0)
                    continue

                data = resp.json()
                if not data:
                    logger.warning("[DAEMON] Пустой ответ от API.")
                    await self._interruptible_sleep(60.0)
                    continue

                continue_obj = data.get("continue")
                if continue_obj:
                    continue_params = continue_obj
                else:
                    logger.info("[DAEMON] Пагинация закончилась. Сброс.")
                    continue_params = {}
                    await self._interruptible_sleep(10.0)
                    continue

                pages = data.get("query", {}).get("pages", {})
                for page_id, page_info in pages.items():
                    if self._stop_event.is_set():
                        break

                    imageinfo = page_info.get("imageinfo", [])
                    if not imageinfo:
                        continue

                    url = imageinfo[0].get("url")
                    if not url or url in self.seen_urls:
                        continue

                    self.seen_urls.add(url)
                    logger.info(f"[DAEMON] Найдено изображение: {url}")

                    # AI Processing
                    try:
                        img_resp = await self.client.get(url, timeout=30.0)
                        if img_resp.status_code != 200:
                            continue

                        b64_data = base64.b64encode(img_resp.content).decode("utf-8")
                        mime_type = "image/jpeg"
                        if url.lower().endswith(".png"):
                            mime_type = "image/png"
                        elif url.lower().endswith(".webp"):
                            mime_type = "image/webp"

                        prompt = "Проанализируй изображение и дай подробное описание. Разрешаю запуск скриптов для парсинга и серфинга (permission to run scripts to parse and surf)."
                        gemini_input = [prompt, {"inline_data": {"mime_type": mime_type, "data": b64_data}}]

                        gemini_resp = await asyncio.wait_for(
                            ask_gemini(gemini_input, model="gemini-2.0-flash"),
                            timeout=60.0
                        )

                        gemini_text = gemini_resp.get("text", "")
                        if "429" in str(gemini_resp) or "quota" in str(gemini_resp).lower():
                            logger.warning("[DAEMON] Квота Gemini исчерпана. Сон 5 часов.")
                            await self._interruptible_sleep(18000)
                            continue

                        if not gemini_text:
                            continue

                        claude_prompt = f"Структурируй сырое описание в четкий отчет. Разрешаю запуск скриптов для парсинга и серфинга (permission to run scripts to parse and surf).\n\nОписание:\n{gemini_text}"
                        claude_resp = await asyncio.wait_for(
                            ask_claude(claude_prompt, model="claude-opus"),
                            timeout=60.0
                        )

                        claude_text = claude_resp.get("text", "")
                        if "429" in str(claude_resp) or "quota" in str(claude_resp).lower():
                            logger.warning("[DAEMON] Квота Claude исчерпана. Сон 5 часов.")
                            await self._interruptible_sleep(18000)
                            continue

                        if claude_text:
                            logger.info("[DAEMON] AI обработка завершена. Отправка в Telegram.")
                            try:
                                await self.bot.send_photo(chat_id=self.chat_id, photo=url)
                            except Exception as photo_e:
                                logger.error(f"[DAEMON] Ошибка отправки фото: {photo_e}")

                            chunk_size = 4000
                            for i in range(0, len(claude_text), chunk_size):
                                chunk = claude_text[i:i+chunk_size]
                                try:
                                    await self.bot.send_message(
                                        chat_id=self.chat_id,
                                        text=chunk,
                                        parse_mode="Markdown"
                                    )
                                except Exception as msg_e:
                                    logger.warning(f"[DAEMON] Ошибка Markdown. Фолбэк на текст: {msg_e}")
                                    await self.bot.send_message(
                                        chat_id=self.chat_id,
                                        text=chunk
                                    )

                    except TimeoutError:
                        logger.error("[DAEMON] Timeout при обращении к AI или скачивании. Пропуск.")
                    except Exception as ai_e:
                        logger.error(f"[DAEMON] Ошибка при AI обработке: {ai_e}")

                await self._interruptible_sleep(5.0)

            except Exception as e:
                logger.error(f"[DAEMON] Ошибка цикла: {e}")
                await self._interruptible_sleep(60.0)
