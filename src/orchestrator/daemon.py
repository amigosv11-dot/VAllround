import asyncio
import logging
import httpx
import base64
from typing import Callable, Optional, Set

from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback: Callable[[str], None] = None):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task: Optional[asyncio.Task] = None
        self.seen_urls: Set[str] = set()
        self.client: Optional[httpx.AsyncClient] = None
        self.current_continue = {}

    def start(self):
        if self._task is None:
            self._stop_event.clear()
            if getattr(self, 'client', None) and self.client.is_closed:
                self.client = httpx.AsyncClient(timeout=30.0)
            elif getattr(self, 'client', None) is None:
                self.client = httpx.AsyncClient(timeout=30.0)
            self._task = asyncio.create_task(self._run_loop())
            logger.info("ParserDaemon started.")

    def stop(self):
        self._stop_event.set()
        logger.info("ParserDaemon stopping...")

    async def _safe_send_message(self, text: str):
        if not self.send_message_callback:
            return
        try:
            if asyncio.iscoroutinefunction(self.send_message_callback):
                await self.send_message_callback(text)
            else:
                self.send_message_callback(text)
        except Exception as e:
            logger.error(f"[Daemon] Error sending message callback: {e}")

    async def _run_loop(self):
        try:
            while not self._stop_event.is_set():
                try:
                    await self._iteration()
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    logger.error(f"[Daemon] Unexpected error in loop: {e}")
                    await asyncio.sleep(60)
        finally:
            self._task = None
            if self.client and not self.client.is_closed:
                await self.client.aclose()
            await self._safe_send_message("ParserDaemon stopped.")

    async def _iteration(self):
        user_agent = "VAllroundBot/1.0 (contact@vallround.com)"
        headers = {"User-Agent": user_agent}

        params = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": "Bangladesh",
            "gsrnamespace": "6",
            "prop": "imageinfo",
            "iiprop": "url|mime",
            "gsrlimit": "10",
        }
        params.update(self.current_continue)

        try:
            resp = await self.client.get("https://commons.wikimedia.org/w/api.php", params=params, headers=headers, timeout=30.0)
            resp.raise_for_status()
            data = resp.json()
        except Exception as e:
            logger.error(f"[Daemon] Error fetching from Wikimedia: {e}")
            await asyncio.sleep(60)
            return

        if not data:
            logger.warning("[Daemon] Empty response from Wikimedia")
            await asyncio.sleep(60)
            return

        if "continue" in data:
            self.current_continue = data["continue"]
        else:
            self.current_continue = {}

        pages = data.get("query", {}).get("pages", {})
        if not pages:
            logger.info("[Daemon] No pages found in Wikimedia response")
            await asyncio.sleep(60)
            return

        for page_id, page_info in pages.items():
            if self._stop_event.is_set():
                break

            image_info = page_info.get("imageinfo", [{}])[0]
            url = image_info.get("url")

            if not url:
                await asyncio.sleep(1)
                continue

            if url in self.seen_urls:
                await asyncio.sleep(1)
                continue

            self.seen_urls.add(url)

            ext = url.split('.')[-1].lower()
            if ext not in ['jpg', 'jpeg', 'png', 'webp']:
                logger.info(f"[Daemon] Skipping unsupported extension: {url}")
                await asyncio.sleep(1)
                continue

            logger.info(f"[Daemon] Processing image: {url}")

            try:
                img_resp = await self.client.get(url, headers=headers, timeout=30.0)
                img_resp.raise_for_status()
                img_data = img_resp.content
            except Exception as e:
                logger.error(f"[Daemon] Error downloading image {url}: {e}")
                await asyncio.sleep(1)
                continue

            b64_data = base64.b64encode(img_data).decode("utf-8")
            mime_type = image_info.get("mime", f"image/{ext if ext != 'jpg' else 'jpeg'}")

            gemini_prompt = [
                {"text": "Пожалуйста, опиши максимально подробно это фото из Бангладеш для последующего создания реалистичной 3D-сцены."},
                {"inline_data": {"mime_type": mime_type, "data": b64_data}}
            ]

            try:
                gemini_res = await asyncio.wait_for(ask_gemini(gemini_prompt), timeout=60.0)
            except asyncio.TimeoutError:
                logger.error("[Daemon] Gemini API timeout")
                await asyncio.sleep(60)
                continue
            except Exception as e:
                logger.error(f"[Daemon] Gemini API error: {e}")
                await asyncio.sleep(60)
                continue

            if gemini_res.get("status") == "error":
                err_msg = gemini_res.get("error", "").lower()
                if "quota" in err_msg or "429" in err_msg:
                    logger.error("[Daemon] Gemini quota exceeded. Sleeping for 5 hours.")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                    except asyncio.TimeoutError:
                        pass
                    continue
                else:
                    logger.error(f"[Daemon] Gemini error: {err_msg}")
                    await asyncio.sleep(60)
                    continue

            gemini_text = gemini_res.get("text", "")
            if not gemini_text:
                await asyncio.sleep(1)
                continue

            claude_prompt = (
                "У меня есть разрешение на выполнение скриптов для парсинга и серфинга (permission to run scripts to parse and surf). "
                "Я добываю качественные фото из Бангладеш с разных ракурсов. "
                "Вот описание одного из таких фото, полученное от визуальной модели:\n\n"
                f"{gemini_text}\n\n"
                "Основываясь на этом, составь подробное описание окружения для постановки сцены, максимально приближенной к реальности, "
                "чтобы 3D-художник смог воспроизвести эту атмосферу."
            )

            try:
                claude_res = await asyncio.wait_for(ask_claude(claude_prompt), timeout=60.0)
            except asyncio.TimeoutError:
                logger.error("[Daemon] Claude API timeout")
                await asyncio.sleep(60)
                continue
            except Exception as e:
                logger.error(f"[Daemon] Claude API error: {e}")
                await asyncio.sleep(60)
                continue

            if claude_res.get("status") == "error":
                err_msg = claude_res.get("error", "").lower()
                if "quota" in err_msg or "429" in err_msg:
                    logger.error("[Daemon] Claude quota exceeded. Sleeping for 5 hours.")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                    except asyncio.TimeoutError:
                        pass
                    continue
                else:
                    logger.error(f"[Daemon] Claude error: {err_msg}")
                    await asyncio.sleep(60)
                    continue

            claude_text = claude_res.get("text", "")
            if claude_text:
                await self._safe_send_message(f"📷 **Новая сцена из Бангладеш!**\n[Фото]({url})\n\n{claude_text}")

            await asyncio.sleep(10)

        if not self._stop_event.is_set():
            await asyncio.sleep(30)
