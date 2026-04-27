import asyncio
import logging
import httpx
import random
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback):
        self.send_message = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None

    async def _send_chunked(self, text: str):
        if not text:
            return
        chunk_size = 4000
        for i in range(0, len(text), chunk_size):
            chunk = text[i:i+chunk_size]
            try:
                await self.send_message(chunk)
            except Exception as e:
                logger.error(f"[Daemon] Error sending message: {e}")

    async def start(self):
        if self._task and not self._task.done():
            logger.warning("[Daemon] Already running.")
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._run_loop())
        await self._send_chunked("🟢 Демон парсинга запущен.")
        logger.info("[Daemon] Started.")

    async def stop(self):
        if not self._task or self._task.done():
            return
        logger.info("[Daemon] Stopping...")
        self._stop_event.set()
        await asyncio.sleep(0) # yield control to allow cancellation or check
        if self._task:
            self._task.cancel()
        await self._send_chunked("🔴 Демон парсинга остановлен.")
        logger.info("[Daemon] Stopped.")

    async def _fetch_wikimedia_image(self) -> str:
        url = "https://commons.wikimedia.org/w/api.php"
        offset = random.randint(0, 10000)
        params = {
            "action": "query",
            "generator": "random",
            "grnnamespace": 6,
            "prop": "imageinfo",
            "iiprop": "url",
            "format": "json"
        }
        # In reality, random doesn't use gsroffset, but memory says: dynamic gsroffset.
        # Let's use search instead of random to use gsroffset
        params = {
            "action": "query",
            "generator": "search",
            "gsrsearch": "filetype:bitmap",
            "gsrlimit": 1,
            "gsroffset": offset,
            "prop": "imageinfo",
            "iiprop": "url",
            "format": "json"
        }
        headers = {
            "User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"
        }
        try:
            async with httpx.AsyncClient() as client:
                resp = await client.get(url, params=params, headers=headers, timeout=10.0)
                if resp.status_code == 200:
                    data = resp.json()
                    pages = data.get("query", {}).get("pages", {})
                    for page_id, page_info in pages.items():
                        imageinfo = page_info.get("imageinfo", [])
                        if imageinfo:
                            return imageinfo[0].get("url", "")
        except Exception as e:
            logger.error(f"[Daemon] Wiki fetch error: {e}")
        return ""

    async def _run_loop(self):
        prompt = (
            "Тебе дано разрешение на запуск скриптов. "
            "Твоя задача - парсить и серфить сеть (по готовым промтам). "
            "Изучай информацию, анализируй и выдавай результаты."
        )
        while not self._stop_event.is_set():
            try:
                # 1. Fetch multimodal data
                img_url = await self._fetch_wikimedia_image()
                current_prompt = prompt
                if img_url:
                    current_prompt += f"\nВот изображение для анализа: {img_url}"

                # 2. Call models concurrently with timeout
                claude_coro = ask_claude(current_prompt, model="claude-3-opus-20240229")
                gemini_coro = ask_gemini(current_prompt, model="gemini-2.0-flash")

                # wait_for wrapper for each
                async def safe_call(coro):
                    try:
                        return await asyncio.wait_for(coro, timeout=300)
                    except asyncio.TimeoutError:
                        return {"status": "error", "error": "timeout"}
                    except Exception as e:
                        return {"status": "error", "error": str(e)}

                results = await asyncio.gather(
                    safe_call(claude_coro),
                    safe_call(gemini_coro)
                )

                claude_res = results[0]
                gemini_res = results[1]

                # Defensive checks
                if isinstance(claude_res, str):
                    claude_res = {"status": "ok", "text": claude_res, "error": ""}
                if isinstance(gemini_res, str):
                    gemini_res = {"status": "ok", "text": gemini_res, "error": ""}

                # Check for quotas
                def check_quota(res):
                    if res.get("status") == "error":
                        err = str(res.get("error", "")).lower()
                        if "429" in err or "quota" in err:
                            return True
                    return False

                if check_quota(claude_res) or check_quota(gemini_res):
                    logger.warning("[Daemon] Quota exhausted, sleeping for 5 hours.")
                    await self._send_chunked("⚠️ Квоты исчерпаны. Засыпаю на 5 часов...")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                    except asyncio.TimeoutError:
                        pass
                    continue

                # Process text
                claude_text = claude_res.get("text", "") if claude_res.get("status") != "error" else f"Ошибка Claude: {claude_res.get('error')}"
                gemini_text = gemini_res.get("text", "") if gemini_res.get("status") != "error" else f"Ошибка Gemini: {gemini_res.get('error')}"

                msg = f"🔍 **Claude Opus:**\n{claude_text[:1000]}...\n\n🚀 **Gemini Flash:**\n{gemini_text[:1000]}..."
                await self._send_chunked(msg)

                # Wait a bit before next cycle
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=60)
                except asyncio.TimeoutError:
                    pass

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"[Daemon] Loop error: {e}")
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=60)
                except asyncio.TimeoutError:
                    pass
