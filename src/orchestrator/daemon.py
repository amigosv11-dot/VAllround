import asyncio
import logging
import httpx
import base64
import time
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

def infer_mime_type(url: str) -> str:
    lower_url = url.lower()
    if lower_url.endswith(".png"):
        return "image/png"
    elif lower_url.endswith(".webp"):
        return "image/webp"
    else:
        return "image/jpeg"

class ParserDaemon:
    def __init__(self, send_message_callback, send_photo_callback):
        self.send_message_callback = send_message_callback
        self.send_photo_callback = send_photo_callback
        self.is_running = False
        self._stop_event = asyncio.Event()
        self.client = None
        self.task = None

    async def start(self):
        if self.is_running:
            return
        self.is_running = True
        self._stop_event.clear()
        self.client = httpx.AsyncClient(
            timeout=30.0,
            headers={"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}
        )
        self.task = asyncio.create_task(self.run_loop())
        logger.info("[DAEMON] ParserDaemon started.")

    async def stop(self):
        if not self.is_running:
            return
        self.is_running = False
        self._stop_event.set()
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        if self.client:
            await self.client.aclose()
            self.client = None
        logger.info("[DAEMON] ParserDaemon stopped.")

    async def interruptible_sleep(self, seconds: float):
        """Sleeps for a total of `seconds` but checks for stop event every 0.5s."""
        end_time = asyncio.get_event_loop().time() + seconds
        while asyncio.get_event_loop().time() < end_time:
            if self._stop_event.is_set():
                break
            await asyncio.sleep(0.5)

    async def run_loop(self):
        seen_urls = set()
        continue_params = {}

        while not self._stop_event.is_set():
            params = {
                "action": "query",
                "format": "json",
                "generator": "search",
                "gsrsearch": "Bangladesh",
                "gsrnamespace": "6",
                "gsrlimit": "10",
                "prop": "imageinfo",
                "iiprop": "url",
            }
            params.update(continue_params)

            try:
                response = await self.client.get("https://commons.wikimedia.org/w/api.php", params=params)
                if response.status_code != 200:
                    logger.error(f"[DAEMON] HTTP error from Commons API: {response.status_code}")
                    await self.interruptible_sleep(60)
                    continue

                data = response.json()
                if not data:
                    logger.error("[DAEMON] Empty response from Commons API")
                    await self.interruptible_sleep(60)
                    continue

                if "continue" in data:
                    continue_params = data["continue"]
                else:
                    logger.info("[DAEMON] Pagination ended. Resetting.")
                    continue_params = {}
                    await self.interruptible_sleep(300)
                    continue

                pages = data.get("query", {}).get("pages", {})
                for page_id, page_info in pages.items():
                    if self._stop_event.is_set():
                        break

                    imageinfo = page_info.get("imageinfo", [])
                    if not imageinfo:
                        continue

                    image_url = imageinfo[0].get("url")
                    if not image_url or image_url in seen_urls:
                        continue

                    seen_urls.add(image_url)

                    logger.info(f"[DAEMON] Found new image: {image_url}")

                    try:
                        # 1. Download image
                        img_resp = await self.client.get(image_url)
                        if img_resp.status_code != 200:
                            logger.error(f"[DAEMON] Failed to download image: {image_url}")
                            continue

                        b64_data = base64.b64encode(img_resp.content).decode("utf-8")
                        mime_type = infer_mime_type(image_url)

                        # 2. Ask Gemini
                        gemini_prompt = (
                            "Опиши подробно всё окружение, людей, объекты и атмосферу на этом фото из Бангладеш. "
                            "Мне нужно максимально реалистичное описание для постановки сцены. "
                            "(У тебя есть разрешение запускать скрипты для парсинга и серфинга, если это нужно)."
                        )
                        gemini_input = [
                            gemini_prompt,
                            {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                        ]

                        logger.info(f"[DAEMON] Sending {image_url} to Gemini...")
                        gemini_res = await asyncio.wait_for(
                            ask_gemini(gemini_input, model="gemini-2.0-flash"),
                            timeout=60.0
                        )

                        raw_description = gemini_res.get("text", "")
                        if not raw_description:
                            logger.warning(f"[DAEMON] Empty response from Gemini for {image_url}")
                            continue

                        # Handle quota
                        if "429" in str(gemini_res.get("error", "")) or "quota" in str(gemini_res.get("error", "")).lower():
                            logger.warning("[DAEMON] Quota exhausted (Gemini). Sleeping for 5 hours.")
                            await self.interruptible_sleep(5 * 3600)
                            continue

                        # 3. Ask Claude
                        claude_prompt = (
                            f"На основе этого сырого описания фото из Бангладеш, составь качественный, структурированный "
                            f"отчет об окружении для постановки максимально приближенной к реальности сцены.\n\n"
                            f"Описание: {raw_description}\n\n"
                            "(У тебя есть разрешение запускать скрипты для парсинга и серфинга, если это нужно)."
                        )

                        logger.info(f"[DAEMON] Sending {image_url} description to Claude...")
                        claude_res = await asyncio.wait_for(
                            ask_claude(claude_prompt, model="claude-opus"),
                            timeout=90.0
                        )

                        final_report = claude_res.get("text", "")
                        if not final_report:
                            logger.warning(f"[DAEMON] Empty response from Claude for {image_url}")
                            continue

                        # Handle quota
                        if "429" in str(claude_res.get("error", "")) or "quota" in str(claude_res.get("error", "")).lower():
                            logger.warning("[DAEMON] Quota exhausted (Claude). Sleeping for 5 hours.")
                            await self.interruptible_sleep(5 * 3600)
                            continue

                        logger.info(f"[DAEMON] Successfully processed {image_url}")

                        # Send photo (without caption)
                        try:
                            await self.send_photo_callback(photo=image_url)
                        except Exception as e:
                            logger.error(f"[DAEMON] Error sending photo: {e}")

                        # Send description (chunked if > 4000 chars)
                        chunk_size = 4000
                        chunks = [final_report[i:i + chunk_size] for i in range(0, len(final_report), chunk_size)]

                        for chunk in chunks:
                            try:
                                await self.send_message_callback(text=chunk, parse_mode="Markdown")
                            except Exception:
                                # Fallback to plain text
                                try:
                                    await self.send_message_callback(text=chunk)
                                except Exception as e2:
                                    logger.error(f"[DAEMON] Error sending message chunk: {e2}")

                    except asyncio.TimeoutError:
                        logger.error(f"[DAEMON] Timeout processing {image_url}. Restarting cycle.")
                    except Exception as e:
                        logger.error(f"[DAEMON] Error during AI processing: {e}")

                    await self.interruptible_sleep(5)

            except Exception as e:
                logger.error(f"[DAEMON] Error fetching from Commons API: {e}")
                await self.interruptible_sleep(60)

            await self.interruptible_sleep(10)
