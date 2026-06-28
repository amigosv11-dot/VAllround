import asyncio
import logging
import httpx
import base64
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude
from src.config.settings import TELEGRAM

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, bot):
        self.bot = bot
        self._stop_event = asyncio.Event()
        self._task = None
        self.client = None

    async def start(self):
        if self._task is not None:
            logger.warning("ParserDaemon is already running.")
            return

        self._stop_event.clear()
        self.client = httpx.AsyncClient(timeout=30.0, headers={'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'})
        self._task = asyncio.create_task(self._run_loop())
        logger.info("ParserDaemon started.")

    async def stop(self):
        if self._task is None:
            return

        logger.info("Stopping ParserDaemon...")
        self._stop_event.set()
        await self._task
        self._task = None
        if self.client:
            await self.client.aclose()
            self.client = None
        logger.info("ParserDaemon stopped.")

    async def _interruptible_sleep(self, duration: float) -> bool:
        """Sleeps in small chunks to allow for quick interruption. Returns True if interrupted."""
        chunk = 0.5
        elapsed = 0.0
        while elapsed < duration:
            if self._stop_event.is_set():
                return True
            await asyncio.sleep(chunk)
            elapsed += chunk
        return self._stop_event.is_set()

    async def _run_loop(self):
        logger.info("ParserDaemon loop running.")
        continue_params = {}
        seen_urls = set()

        try:
            while not self._stop_event.is_set():
                url = "https://commons.wikimedia.org/w/api.php"
                params = {
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrsearch": "Bangladesh",
                    "gsrnamespace": "6",
                    "gsrlimit": "5",
                    "prop": "imageinfo",
                    "iiprop": "url",
                }
                params.update(continue_params)

                try:
                    resp = await self.client.get(url, params=params)
                    resp.raise_for_status()
                    data = resp.json()
                except Exception as e:
                    logger.error(f"Error fetching from Wikimedia Commons API: {e}")
                    if await self._interruptible_sleep(60.0):
                        break
                    continue

                if not data:
                    logger.warning("Empty response from API")
                    if await self._interruptible_sleep(60.0):
                        break
                    continue

                pages = data.get("query", {}).get("pages", {})
                if not pages:
                    logger.info("No pages found, possibly end of results.")
                    continue_params = {}
                    if await self._interruptible_sleep(300.0):
                        break
                    continue

                for page_id, page_info in pages.items():
                    if self._stop_event.is_set():
                        break
                    image_info = page_info.get("imageinfo", [])
                    if not image_info:
                        continue

                    image_url = image_info[0].get("url")
                    if not image_url or image_url in seen_urls:
                        continue

                    seen_urls.add(image_url)
                    logger.info(f"Found image: {image_url}")

                    try:
                        # 1. Download image
                        img_resp = await self.client.get(image_url, timeout=30.0)
                        img_resp.raise_for_status()
                        img_bytes = img_resp.content
                        b64_data = base64.b64encode(img_bytes).decode("utf-8")

                        mime_type = "image/jpeg"
                        if image_url.lower().endswith(".png"):
                            mime_type = "image/png"
                        elif image_url.lower().endswith(".webp"):
                            mime_type = "image/webp"
                        elif image_url.lower().endswith(".gif"):
                            mime_type = "image/gif"

                        # 2. Ask Gemini
                        gemini_prompt = "Опиши подробно, что изображено на фото. Окружение, детали. У тебя есть permission to run scripts to parse and surf."
                        gemini_payload = [
                            gemini_prompt,
                            {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                        ]

                        gemini_task = ask_gemini(gemini_payload, model="gemini-2.0-flash")
                        gemini_res = await asyncio.wait_for(gemini_task, timeout=90.0)

                        if gemini_res.get("status") == "error":
                            err_msg = gemini_res.get("error", "").lower()
                            if "quota" in err_msg or "429" in err_msg:
                                logger.warning("Gemini quota exceeded, sleeping for 5 hours.")
                                if await self._interruptible_sleep(5 * 3600):
                                    break
                            continue

                        raw_desc = gemini_res.get("text", "")
                        if not raw_desc:
                            continue

                        # 3. Ask Claude
                        claude_prompt = f"На основе этого сырого описания: '{raw_desc}' и URL: {image_url}, составь подробный структурированный отчет для постановки сцены максимально приближенной к реальности. У тебя есть permission to run scripts to parse and surf."
                        claude_task = ask_claude(claude_prompt, model="claude-opus")
                        claude_res = await asyncio.wait_for(claude_task, timeout=90.0)

                        if claude_res.get("status") == "error":
                            err_msg = claude_res.get("error", "").lower()
                            if "quota" in err_msg or "429" in err_msg:
                                logger.warning("Claude quota exceeded, sleeping for 5 hours.")
                                if await self._interruptible_sleep(5 * 3600):
                                    break
                            continue

                        final_report = claude_res.get("text", "")
                        if not final_report:
                            continue

                        # Store report for messaging step
                        self._last_report = final_report
                        self._last_image_url = image_url

                        chat_id = TELEGRAM.get("chat_id")
                        if chat_id:
                            try:
                                await self.bot.send_photo(chat_id=chat_id, photo=image_url)
                            except Exception as e:
                                logger.error(f"Error sending photo: {e}")

                            chunk_size = 4000
                            for i in range(0, len(final_report), chunk_size):
                                chunk = final_report[i:i + chunk_size]
                                try:
                                    await self.bot.send_message(chat_id=chat_id, text=chunk, parse_mode="Markdown")
                                except Exception as e:
                                    logger.warning(f"Markdown send failed, falling back to plain text: {e}")
                                    try:
                                        await self.bot.send_message(chat_id=chat_id, text=chunk)
                                    except Exception as ex:
                                        logger.error(f"Failed to send text chunk: {ex}")

                    except asyncio.TimeoutError:
                        logger.warning(f"Timeout processing image {image_url}")
                        continue
                    except Exception as e:
                        logger.error(f"Error processing image {image_url}: {e}")
                        continue


                    if await self._interruptible_sleep(2.0):
                        break

                if "continue" in data:
                    continue_params = data["continue"]
                else:
                    logger.info("No continue object, pagination ended. Resetting.")
                    continue_params = {}
                    if await self._interruptible_sleep(300.0):
                        break
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error(f"ParserDaemon error: {e}")
        finally:
            logger.info("ParserDaemon loop exited.")
