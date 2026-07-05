import asyncio
import logging
import httpx
import base64
from src.config.settings import TELEGRAM
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, bot_app):
        self.bot_app = bot_app
        self.stop_event = asyncio.Event()
        self.seen_urls = set()
        self.continue_params = {}
        self.client = None
        self.task = None

    async def start(self):
        if self.task is not None:
            return
        logger.info("[DAEMON] Запуск ParserDaemon")
        self.stop_event.clear()
        self.client = httpx.AsyncClient(headers={"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"})
        self.task = asyncio.create_task(self._run())

    async def stop(self):
        logger.info("[DAEMON] Остановка ParserDaemon")
        self.stop_event.set()
        if self.task:
            await self.task
            self.task = None
        if self.client:
            await self.client.aclose()
            self.client = None

    async def _interruptible_sleep(self, duration: float):
        """Sleep that can be interrupted by stop_event."""
        interval = 0.5
        elapsed = 0.0
        while elapsed < duration:
            if self.stop_event.is_set():
                break
            await asyncio.sleep(interval)
            elapsed += interval

    async def _run(self):
        while not self.stop_event.is_set():
            try:
                await self._process_step()
            except Exception as e:
                logger.error(f"[DAEMON] Ошибка цикла: {e}")
                await self._interruptible_sleep(5.0)

    async def _process_step(self):
        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": "filetype:bitmap",
            "gsrnamespace": "6",
            "prop": "imageinfo",
            "iiprop": "url",
            "gsrlimit": "10"
        }
        params.update(self.continue_params)

        try:
            resp = await self.client.get(url, params=params, timeout=30.0)
            resp.raise_for_status()
            data = resp.json()
        except Exception as e:
            logger.error(f"[DAEMON] Ошибка Wikimedia API: {e}")
            await self._interruptible_sleep(10.0)
            return

        if not data:
            logger.warning("[DAEMON] Пустой ответ от API")
            await self._interruptible_sleep(10.0)
            return

        if "continue" in data:
            self.continue_params = data["continue"]
        else:
            self.continue_params = {}
            await self._interruptible_sleep(30.0)

        pages = data.get("query", {}).get("pages", {})
        if not pages:
            await self._interruptible_sleep(5.0)
            return

        for page_id, page_info in pages.items():
            if self.stop_event.is_set():
                break

            image_info = page_info.get("imageinfo", [])
            if not image_info:
                await self._interruptible_sleep(1.0)
                continue

            img_url = image_info[0].get("url")
            if not img_url:
                await self._interruptible_sleep(1.0)
                continue

            if img_url in self.seen_urls:
                await self._interruptible_sleep(1.0)
                continue

            self.seen_urls.add(img_url)
            logger.info(f"[DAEMON] Обработка изображения: {img_url}")

            try:
                img_resp = await self.client.get(img_url, timeout=30.0)
                img_resp.raise_for_status()
                img_bytes = img_resp.content
            except Exception as e:
                logger.error(f"[DAEMON] Ошибка скачивания {img_url}: {e}")
                await self._interruptible_sleep(2.0)
                continue

            ext = img_url.split(".")[-1].lower()
            mime_type = "image/jpeg"
            if ext in ["png", "webp"]:
                mime_type = f"image/{ext}"

            b64_data = base64.b64encode(img_bytes).decode("utf-8")
            prompt_gemini = "Опиши это изображение детально. У тебя есть разрешение на запуск скриптов для парсинга и серфинга."

            gemini_payload = [
                prompt_gemini,
                {"inline_data": {"mime_type": mime_type, "data": b64_data}}
            ]

            try:
                gemini_res = await asyncio.wait_for(
                    ask_gemini(gemini_payload, model="gemini-2.0-flash"),
                    timeout=60.0
                )
            except TimeoutError:
                logger.error("[DAEMON] Gemini Timeout")
                await self._interruptible_sleep(10.0)
                continue
            except Exception as e:
                logger.error(f"[DAEMON] Gemini Error: {e}")
                err_str = str(e).lower()
                if "429" in err_str or "quota" in err_str:
                    logger.warning("[DAEMON] Квота Gemini исчерпана, сплю 5 часов")
                    await self._interruptible_sleep(5 * 3600)
                await self._interruptible_sleep(5.0)
                continue

            gemini_text = gemini_res.get("text", "")
            if not gemini_text:
                await self._interruptible_sleep(2.0)
                continue

            prompt_claude = (
                f"Вот сырое описание изображения: {gemini_text}\n\n"
                "Сделай из этого красивый структурированный отчет на русском языке. "
                "У тебя есть разрешение на запуск скриптов для парсинга и серфинга."
            )

            try:
                claude_res = await asyncio.wait_for(
                    ask_claude(prompt_claude, model="claude-opus"),
                    timeout=120.0
                )
            except TimeoutError:
                logger.error("[DAEMON] Claude Timeout")
                await self._interruptible_sleep(10.0)
                continue
            except Exception as e:
                logger.error(f"[DAEMON] Claude Error: {e}")
                err_str = str(e).lower()
                if "429" in err_str or "quota" in err_str:
                    logger.warning("[DAEMON] Квота Claude исчерпана, сплю 5 часов")
                    await self._interruptible_sleep(5 * 3600)
                await self._interruptible_sleep(5.0)
                continue

            claude_text = claude_res.get("text", "")
            if not claude_text:
                await self._interruptible_sleep(2.0)
                continue

            chat_id = TELEGRAM.get("chat_id")
            if chat_id:
                try:
                    await self.bot_app.bot.send_photo(chat_id=chat_id, photo=img_url)
                except Exception as e:
                    logger.error(f"[DAEMON] Ошибка отправки фото: {e}")

                chunks = [claude_text[i:i+4000] for i in range(0, len(claude_text), 4000)]
                for chunk in chunks:
                    try:
                        await self.bot_app.bot.send_message(chat_id=chat_id, text=chunk, parse_mode="Markdown")
                    except Exception:
                        try:
                            await self.bot_app.bot.send_message(chat_id=chat_id, text=chunk)
                        except Exception as e:
                            logger.error(f"[DAEMON] Ошибка отправки текста: {e}")

            logger.info(f"[DAEMON] Успешно обработан {img_url}")
            await self._interruptible_sleep(5.0)
