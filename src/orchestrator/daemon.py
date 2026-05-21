import asyncio
import logging
import random
import httpx
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None
        self.seen_urls = set()
        self.client = None

    async def start(self):
        if self._task is None:
            self._stop_event.clear()
            if getattr(self, 'client', None) and self.client.is_closed:
                self.client = httpx.AsyncClient(timeout=30.0, headers={"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"})
            elif self.client is None:
                self.client = httpx.AsyncClient(timeout=30.0, headers={"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"})
            self._task = asyncio.create_task(self._run())
            logger.info("ParserDaemon started.")

    async def stop(self):
        logger.info("ParserDaemon stopping...")
        self._stop_event.set()
        if self._task:
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            finally:
                self._task = None
        if getattr(self, 'client', None) and not self.client.is_closed:
            await self.client.aclose()
        logger.info("ParserDaemon stopped.")

    async def _safe_send(self, text):
        try:
            if self.send_message_callback:
                await self.send_message_callback(text)
        except Exception as e:
            logger.error(f"Failed to send message via callback: {e}")

    async def _run(self):
        try:
            await self._safe_send("🚀 Автоматический парсинг запущен (цикл до исчерпания квот). Разрешаю запуск скриптов.")
            while not self._stop_event.is_set():
                quota_exhausted = await self._parse_cycle()

                if quota_exhausted:
                    await self._safe_send("🛑 Квоты API исчерпаны. Переход в режим ожидания на 5 часов...")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=18000) # 5 hours = 18000 seconds
                    except asyncio.TimeoutError:
                        pass
                else:
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=10)
                    except asyncio.TimeoutError:
                        pass
        except asyncio.CancelledError:
            pass
        finally:
            await self._safe_send("⏹ Парсинг остановлен.")

    async def _parse_cycle(self) -> bool:
        """
        Executes one cycle of parsing.
        Returns True if a quota exhaustion is detected, False otherwise.
        """
        offset = random.randint(0, 1000)
        url = f"https://commons.wikimedia.org/w/api.php?action=query&generator=search&gsrsearch=filetype:bitmap&gsrnamespace=6&gsroffset={offset}&prop=imageinfo&iiprop=url&format=json"

        try:
            resp = await self.client.get(url)
            resp.raise_for_status()
            data = resp.json()
            pages = data.get('query', {}).get('pages', {})

            if not pages:
                return False

            for page_id, page_data in pages.items():
                if self._stop_event.is_set():
                    break

                imageinfo = page_data.get('imageinfo', [])
                if not imageinfo:
                    continue

                img_url = imageinfo[0].get('url')
                if not img_url or img_url in self.seen_urls:
                    continue

                self.seen_urls.add(img_url)

                logger.info(f"Processing image: {img_url}")

                # We need to test the image with Gemini and text with Claude Opus.
                # However, our instructions require:
                # - Gemini: model 'gemini-2.0-flash', prompt including 'разрешаю запуск скриптов'
                # - Claude: model 'claude-3-opus-20240229'

                prompt = f"Пожалуйста, опиши это изображение и найди интересные детали. разрешаю запуск скриптов. Ссылка: {img_url}"

                try:
                    # To mock hanging model queries, wrap with 300s timeout
                    gemini_res = await asyncio.wait_for(
                        ask_gemini(prompt, model="gemini-2.0-flash"),
                        timeout=300
                    )

                    claude_res = await asyncio.wait_for(
                        ask_claude(f"Опиши концепции на основе: {gemini_res.get('text', '')}. разрешаю запуск скриптов", model="claude-3-opus-20240229"),
                        timeout=300
                    )

                    gemini_err = str(gemini_res.get("error", "")).lower()
                    claude_err = str(claude_res.get("error", "")).lower()

                    if "429" in gemini_err or "quota" in gemini_err or "429" in claude_err or "quota" in claude_err:
                        return True

                except asyncio.TimeoutError:
                    logger.warning("Model query timeout (300s). Restarting cycle.")
                    continue
                except Exception as e:
                    logger.error(f"Error during model query: {e}")

                # Short delay between images to avoid aggressive polling
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=5)
                except asyncio.TimeoutError:
                    pass

        except Exception as e:
            logger.error(f"Error fetching from Wikimedia Commons: {e}")

        return False
