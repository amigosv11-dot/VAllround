import asyncio
import logging
import httpx
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self):
        self.is_running = False
        self.task = None

    async def start(self):
        if self.is_running:
            return "Парсер уже запущен."
        self.is_running = True
        self.task = asyncio.create_task(self._run_loop())
        return "Парсинг запущен."

    async def stop(self):
        if not self.is_running:
            return "Парсер не запущен."
        self.is_running = False
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        return "Парсинг остановлен."

    async def fetch_image_from_wikimedia(self):
        try:
            async with httpx.AsyncClient() as client:
                url = "https://commons.wikimedia.org/w/api.php"
                params = {
                    "action": "query",
                    "format": "json",
                    "prop": "imageinfo",
                    "generator": "random",
                    "grnnamespace": "6",
                    "iiprop": "url",
                }
                response = await client.get(url, params=params, timeout=10.0)
                if response.status_code == 200:
                    data = response.json()
                    pages = data.get("query", {}).get("pages", {})
                    for page_id, page_info in pages.items():
                        imageinfo = page_info.get("imageinfo", [])
                        if imageinfo:
                            return imageinfo[0].get("url")
        except Exception as e:
            logger.error(f"Ошибка при получении картинки: {e}")
        return None

    async def _run_loop(self):
        while self.is_running:
            logger.info("Начинаем цикл парсинга...")
            try:
                await self._run_parsing_cycle()
            except Exception as e:
                logger.error(f"Ошибка в цикле парсинга: {e}")

            if not self.is_running:
                break

            logger.info("Цикл завершен, спим 5 часов.")
            try:
                await asyncio.sleep(5 * 3600)
            except asyncio.CancelledError:
                break

    async def _run_parsing_cycle(self):
        prompt = (
            "Тебе дано разрешение на запуск скриптов. "
            "Спарси или просерфи нужные данные по нашим стандартным запросам."
        )

        while self.is_running:
            img_url = await self.fetch_image_from_wikimedia()
            task_prompt = prompt
            if img_url:
                task_prompt += f" Вот случайная картинка с Wikimedia: {img_url}. Опиши её."

            # Claude Opus
            try:
                res_opus = await asyncio.wait_for(
                    ask_claude(task_prompt, model="claude-3-opus-20240229"),
                    timeout=300
                )
                res_str = str(res_opus).lower()
                if "quota" in res_str or "429" in res_str:
                    logger.info("Квота Claude исчерпана.")
                    break
            except asyncio.TimeoutError:
                logger.warning("Claude завис, перезапускаем (таймаут).")
            except Exception as e:
                logger.error(f"Ошибка Claude: {e}")

            if not self.is_running:
                break

            # Gemini
            try:
                res_gemini = await asyncio.wait_for(
                    ask_gemini(task_prompt, model="gemini-1.5-flash"),
                    timeout=300
                )
                res_str = str(res_gemini).lower()
                if "quota" in res_str or "429" in res_str:
                    logger.info("Квота Gemini исчерпана.")
                    break
            except asyncio.TimeoutError:
                logger.warning("Gemini завис, перезапускаем (таймаут).")
            except Exception as e:
                logger.error(f"Ошибка Gemini: {e}")
