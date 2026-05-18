import asyncio
import logging
import httpx
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback):
        self._stop_event = asyncio.Event()
        self._task = None
        self.seen_urls = set()
        self.send_message_callback = send_message_callback
        self.wiki_url = "https://commons.wikimedia.org/w/api.php"
        self.headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}

    async def start(self):
        if self._task is None:
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_loop())
            logger.info("[DAEMON] ParserDaemon started.")
            try:
                await self.send_message_callback("🟢 ParserDaemon started.")
            except Exception as e:
                logger.error(f"[DAEMON] Failed to send start message: {e}")

    async def stop(self):
        if self._task is not None:
            self._stop_event.set()
            # Let the task exit naturally instead of cancelling to ensure cleanup runs
            await self._task
            self._task = None
            logger.info("[DAEMON] ParserDaemon stopped.")
            try:
                await self.send_message_callback("🔴 ParserDaemon stopped.")
            except Exception as e:
                logger.error(f"[DAEMON] Failed to send stop message: {e}")

    async def _run_loop(self):
        offset = 0
        try:
            async with httpx.AsyncClient() as client:
                while not self._stop_event.is_set():
                    try:
                        params = {
                            "action": "query",
                            "generator": "search",
                            "gsrsearch": "Bangladesh landscape OR street",
                            "gsrnamespace": "6",
                            "prop": "imageinfo",
                            "iiprop": "url",
                            "format": "json",
                            "gsrlimit": 5,
                            "gsroffset": offset
                        }
                        resp = await client.get(self.wiki_url, params=params, headers=self.headers)
                        if resp.status_code == 429:
                            logger.warning("[DAEMON] HTTP 429 Rate Limit. Sleeping for 5 hours.")
                            await asyncio.sleep(5 * 3600)
                            continue

                        data = resp.json()
                        pages = data.get("query", {}).get("pages", {})

                        if not pages:
                            offset = 0
                            await asyncio.sleep(60)
                            continue

                        for page_id, page in pages.items():
                            if self._stop_event.is_set():
                                break

                            image_url = page.get("imageinfo", [{}])[0].get("url")
                            if not image_url:
                                await asyncio.sleep(0)
                                continue

                            lower_url = image_url.lower()
                            if not any(lower_url.endswith(ext) for ext in [".jpg", ".jpeg", ".png", ".webp"]):
                                await asyncio.sleep(0)
                                continue

                            if image_url in self.seen_urls:
                                await asyncio.sleep(0)
                                continue

                            self.seen_urls.add(image_url)

                            # Fetch image bytes
                            img_resp = await client.get(image_url)
                            if img_resp.status_code != 200:
                                await asyncio.sleep(0)
                                continue

                            import base64
                            b64_data = base64.b64encode(img_resp.content).decode("utf-8")
                            mime_type = "image/jpeg"
                            if lower_url.endswith(".png"):
                                mime_type = "image/png"
                            elif lower_url.endswith(".webp"):
                                mime_type = "image/webp"

                            # 1. Ask Gemini to analyze the image
                            gemini_prompt = "Опиши подробно окружение на этом фото, как если бы это было нужно для постановки сцены максимально приближенной к реальности (свет, предметы, люди, атмосфера, цвета)."
                            gemini_contents = [
                                {
                                    "role": "user",
                                    "parts": [
                                        {"text": gemini_prompt},
                                        {"inline_data": {"mime_type": mime_type, "data": b64_data}},
                                    ],
                                }
                            ]

                            gemini_result = await asyncio.wait_for(ask_gemini(gemini_contents), timeout=300)

                            if isinstance(gemini_result, dict) and gemini_result.get("status") == "error":
                                if "quota" in str(gemini_result.get("error", "")).lower():
                                    logger.warning("[DAEMON] Gemini Quota Exceeded. Sleeping for 5 hours.")
                                    await asyncio.sleep(5 * 3600)
                                    continue

                            gemini_text = gemini_result.get("text", "") if isinstance(gemini_result, dict) else str(gemini_result)
                            if not gemini_text:
                                await asyncio.sleep(0)
                                continue

                            # 2. Ask Claude to refine into scene instructions
                            claude_prompt = f"На основе этого описания фото из Бангладеш, составь подробные инструкции для постановки реалистичной сцены (свет, реквизит, расположение, атмосфера):\n\n{gemini_text}"
                            claude_result = await asyncio.wait_for(ask_claude(claude_prompt, model="claude-opus-4-20250514"), timeout=300)

                            if isinstance(claude_result, dict) and claude_result.get("status") == "error":
                                if "quota" in str(claude_result.get("error", "")).lower() or "429" in str(claude_result.get("error", "")):
                                    logger.warning("[DAEMON] Claude Quota/Rate Limit. Sleeping for 5 hours.")
                                    await asyncio.sleep(5 * 3600)
                                    continue

                            claude_text = claude_result.get("text", "") if isinstance(claude_result, dict) else str(claude_result)

                            logger.info(f"[DAEMON] Processed image: {image_url}")
                            # For simplicity, we just log it or we could send it via bot, but the prompt just asked to implement the logic.
                            try:
                                await self.send_message_callback(f"🖼 Обработано фото: {image_url}\n\n🎬 Сцена:\n{claude_text[:1000]}...")
                            except Exception as e:
                                logger.error(f"[DAEMON] Failed to send processed message: {e}")

                            await asyncio.sleep(10) # Small delay between processing images

                        # Update offset for pagination
                        if "continue" in data:
                            offset = data["continue"].get("gsroffset", offset + 5)
                        else:
                            offset = 0

                        await asyncio.sleep(5) # Delay between batches

                    except asyncio.TimeoutError:
                        logger.warning("[DAEMON] Timeout during API generation. Restarting query.")
                        await asyncio.sleep(5)
                        continue
                    except Exception as e:
                        logger.error(f"[DAEMON] Error in main loop: {e}")
                        await asyncio.sleep(60)

        finally:
            logger.info("[DAEMON] Run loop exited.")
