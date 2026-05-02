import asyncio
import logging
import httpx
from typing import Callable, Awaitable
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback: Callable[[str], Awaitable[None]]):
        self.send_message = send_message_callback
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._gsroffset = 0

    def start(self):
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_loop())
            logger.info("ParserDaemon started")

    async def stop(self):
        if self._task and not self._task.done():
            self._stop_event.set()
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
            logger.info("ParserDaemon stopped")

    async def _send_chunked(self, text: str):
        if not text:
            return
        # Telegram max length is 4096, using 4000 to be safe
        chunk_size = 4000
        for i in range(0, len(text), chunk_size):
            chunk = text[i:i+chunk_size]
            try:
                await self.send_message(chunk)
            except Exception as e:
                logger.error(f"Error sending chunk: {e}")

    async def _fetch_wikimedia_image(self) -> str:
        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "generator": "search",
            "gsrsearch": "filetype:bitmap",
            "gsrnamespace": "6",
            "gsrlimit": "1",
            "gsroffset": str(self._gsroffset),
            "prop": "imageinfo",
            "iiprop": "url",
            "format": "json"
        }
        headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}
        try:
            async with httpx.AsyncClient() as client:
                resp = await client.get(url, params=params, headers=headers, timeout=30)
                resp.raise_for_status()
                data = resp.json()
                self._gsroffset += 1
                pages = data.get("query", {}).get("pages", {})
                for page_id, page_data in pages.items():
                    imageinfo = page_data.get("imageinfo", [])
                    if imageinfo:
                        return imageinfo[0].get("url", "")
        except Exception as e:
            logger.error(f"Wikimedia fetch error: {e}")
        return ""

    async def _run_loop(self):
        prompts = [
            "Тебе дано разрешение на запуск скриптов. Спарси свежие новости технологий.",
            "Тебе дано разрешение на запуск скриптов. Проведи веб-серфинг по последним AI трендам."
        ]
        prompt_idx = 0

        while not self._stop_event.is_set():
            try:
                prompt = prompts[prompt_idx % len(prompts)]
                prompt_idx += 1

                image_url = await self._fetch_wikimedia_image()
                context = f"Image context: {image_url}\n" if image_url else ""
                full_prompt = context + prompt

                await self._send_chunked(f"⏳ Начинаю таску: {full_prompt[:100]}...")

                # Run Claude Opus
                try:
                    claude_res = await asyncio.wait_for(
                        ask_claude(full_prompt, model="claude-3-opus-20240229"),
                        timeout=300
                    )

                    # Defensive check
                    if isinstance(claude_res, str):
                        claude_status = "ok"
                        claude_text = claude_res
                    else:
                        claude_status = claude_res.get("status", "ok")
                        claude_text = claude_res.get("text", str(claude_res))

                    if claude_status == "error" and ("quota" in claude_text.lower() or "rate" in claude_text.lower()):
                        await self._send_chunked("⚠️ Claude quota exhausted. Sleeping for 5 hours.")
                        await asyncio.sleep(5 * 3600)
                        continue
                    else:
                        await self._send_chunked(f"🤖 Claude Opus:\n{claude_text}")

                except asyncio.TimeoutError:
                    await self._send_chunked("⚠️ Claude Opus timed out, restarting task later.")
                except Exception as e:
                    await self._send_chunked(f"⚠️ Claude Opus error: {e}")

                # Run Gemini Flash
                try:
                    gemini_res = await asyncio.wait_for(
                        ask_gemini(full_prompt, model="gemini-2.0-flash"),
                        timeout=300
                    )

                    # Defensive check
                    if isinstance(gemini_res, str):
                        gemini_status = "ok"
                        gemini_text = gemini_res
                    else:
                        gemini_status = gemini_res.get("status", "ok")
                        gemini_text = gemini_res.get("text", str(gemini_res))

                    if gemini_status == "error" and ("quota" in gemini_text.lower() or "rate" in gemini_text.lower()):
                        await self._send_chunked("⚠️ Gemini quota exhausted. Sleeping for 5 hours.")
                        await asyncio.sleep(5 * 3600)
                        continue
                    else:
                        await self._send_chunked(f"🤖 Gemini Flash:\n{gemini_text}")

                except asyncio.TimeoutError:
                    await self._send_chunked("⚠️ Gemini Flash timed out, restarting task later.")
                except Exception as e:
                    await self._send_chunked(f"⚠️ Gemini Flash error: {e}")

                # Small sleep between tasks
                await asyncio.sleep(10)

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Unexpected error in run_loop: {e}")
                await asyncio.sleep(60)
