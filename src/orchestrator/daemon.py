import asyncio
import logging
import httpx
import base64
from typing import Optional
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, bot, chat_id: int):
        self.bot = bot
        self.chat_id = chat_id
        self._stop_event = asyncio.Event()
        self._task: Optional[asyncio.Task] = None
        self.client: Optional[httpx.AsyncClient] = None
        self.seen_urls = set()

    async def start(self):
        if self._task and not self._task.done():
            logger.warning("ParserDaemon is already running.")
            return

        self._stop_event.clear()
        self.client = httpx.AsyncClient(timeout=30.0)
        self._task = asyncio.create_task(self.run())
        logger.info("ParserDaemon started.")

    async def stop(self):
        if not self._task:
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
        """Sleeps for the given duration, but can be interrupted by the stop event.
        Returns True if interrupted, False if sleep completed.
        """
        slept = 0.0
        while slept < duration:
            if self._stop_event.is_set():
                return True
            await asyncio.sleep(0.5)
            slept += 0.5
        return False

    async def process_image(self, image_url: str):
        try:
            # Download image
            resp = await self.client.get(image_url, timeout=30.0)
            resp.raise_for_status()
            image_bytes = resp.content

            # Infer MIME type based on extension or fallback to jpeg
            ext = image_url.split('.')[-1].lower()
            mime_type = "image/png" if ext == "png" else "image/jpeg"

            # Prepare Base64 payload for Gemini
            b64_data = base64.b64encode(image_bytes).decode('utf-8')

            gemini_prompt = "Опиши подробно, что на этом изображении. У тебя есть разрешение на запуск скриптов для парсинга и серфинга."

            # Gemini Vision Analysis
            gemini_payload = [
                gemini_prompt,
                {"inline_data": {"mime_type": mime_type, "data": b64_data}}
            ]

            gemini_resp = await asyncio.wait_for(
                ask_gemini(gemini_payload, model="gemini-2.0-flash"),
                timeout=60.0
            )

            if gemini_resp.get("status") == "error":
                err_msg = gemini_resp.get("error", "")
                if "quota" in err_msg.lower() or "429" in err_msg:
                    logger.warning("Gemini Quota Exceeded. Sleeping for 5 hours.")
                    await self._interruptible_sleep(5 * 3600)
                    return
                else:
                    logger.error(f"Gemini error: {err_msg}")
                    return

            raw_description = gemini_resp.get("text", "")
            if not raw_description:
                return

            # Claude Analysis
            claude_prompt = f"На основе этого описания: '{raw_description}', составь структурированный финальный отчет об изображении по ссылке: {image_url}. У тебя есть разрешение на запуск скриптов для парсинга и серфинга."

            claude_resp = await asyncio.wait_for(
                ask_claude(claude_prompt, model="claude-opus"),
                timeout=60.0
            )

            if claude_resp.get("status") == "error":
                err_msg = claude_resp.get("error", "")
                if "quota" in err_msg.lower() or "429" in err_msg:
                    logger.warning("Claude Quota Exceeded. Sleeping for 5 hours.")
                    await self._interruptible_sleep(5 * 3600)
                    return
                else:
                    logger.error(f"Claude error: {err_msg}")
                    return

            final_report = claude_resp.get("text", "")
            if final_report and self.bot and self.chat_id:
                try:
                    await self.bot.send_photo(chat_id=self.chat_id, photo=image_url)
                except Exception as e:
                    logger.error(f"Failed to send photo: {e}")

                # Chunk and send message
                chunk_size = 4000
                for i in range(0, len(final_report), chunk_size):
                    chunk = final_report[i:i+chunk_size]
                    try:
                        await self.bot.send_message(
                            chat_id=self.chat_id,
                            text=chunk,
                            parse_mode="Markdown"
                        )
                    except Exception as e:
                        logger.warning(f"Markdown send failed, falling back to plain text: {e}")
                        try:
                            await self.bot.send_message(
                                chat_id=self.chat_id,
                                text=chunk
                            )
                        except Exception as inner_e:
                            logger.error(f"Failed to send message chunk: {inner_e}")

        except asyncio.TimeoutError:
            logger.error("AI Model API hang timeout. Continuing...")
        except Exception as e:
            logger.error(f"Error processing image {image_url}: {e}")

    async def run(self):
        headers = {
            'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'
        }
        api_url = "https://commons.wikimedia.org/w/api.php"
        continue_params = {}

        while not self._stop_event.is_set():
            params = {
                "action": "query",
                "format": "json",
                "generator": "search",
                "gsrsearch": "filetype:bitmap",
                "gsrnamespace": "6",
                "prop": "imageinfo",
                "iiprop": "url",
            }
            params.update(continue_params)

            try:
                resp = await self.client.get(api_url, params=params, headers=headers, timeout=30.0)
                resp.raise_for_status()
                data = resp.json()

                if not data:
                    logger.warning("Empty response from Wikimedia Commons API.")
                    if await self._interruptible_sleep(10.0): break
                    continue

                if "query" in data and "pages" in data["query"]:
                    pages = data["query"]["pages"]
                    for page_id, page_info in pages.items():
                        if self._stop_event.is_set():
                            break

                        imageinfo = page_info.get("imageinfo")
                        if not imageinfo:
                            continue

                        image_url = imageinfo[0].get("url")
                        if not image_url or image_url in self.seen_urls:
                            continue

                        self.seen_urls.add(image_url)
                        logger.info(f"Found image: {image_url}")

                        await self.process_image(image_url)

                if "continue" in data:
                    continue_params = data["continue"]
                else:
                    logger.info("Wikimedia Commons API pagination ended. Restarting.")
                    continue_params = {}
                    if await self._interruptible_sleep(30.0): break

            except Exception as e:
                logger.error(f"Error in ParserDaemon run loop: {e}")
                if await self._interruptible_sleep(10.0): break

            if await self._interruptible_sleep(5.0): break
