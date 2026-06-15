import asyncio
import logging
import base64
import httpx
from src.worker.vision import ask_gemini
from src.worker.claude_worker import ask_claude

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_cb, send_photo_cb):
        self.send_message_cb = send_message_cb
        self.send_photo_cb = send_photo_cb
        self._task = None
        self._stop_event = asyncio.Event()
        self.seen_urls = set()
        self.client = None

    async def start(self):
        if self._task is None:
            self._stop_event.clear()
            if getattr(self, 'client', None) is None or self.client.is_closed:
                self.client = httpx.AsyncClient(timeout=30.0)
            self._task = asyncio.create_task(self._run())
            logger.info("ParserDaemon started")

    async def stop(self):
        if self._task is not None:
            self._stop_event.set()
            await self._task
            self._task = None
            if self.client and not self.client.is_closed:
                await self.client.aclose()
            logger.info("ParserDaemon stopped")

    async def _run(self):
        url = "https://commons.wikimedia.org/w/api.php"
        continue_params = {}
        try:
            while not self._stop_event.is_set():
                params = {
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrsearch": "Bangladesh",
                    "gsrnamespace": "6",
                    "prop": "imageinfo",
                    "iiprop": "url",
                    "utf8": "1",
                    "gsrlimit": "2"
                }
                params.update(continue_params)

                try:
                    resp = await self.client.get(url, params=params, headers={'User-Agent': 'VAllroundBot/1.0 (contact@vallround.com)'}, timeout=30.0)
                    if resp.status_code != 200:
                        logger.error(f"Wikimedia API returned status {resp.status_code}")
                        await asyncio.sleep(10)
                        continue

                    data = resp.json()
                    if not data:
                        logger.warning("Empty response from Wikimedia API")
                        await asyncio.sleep(10)
                        continue

                    continue_data = data.get("continue")
                    if continue_data:
                        continue_params = continue_data
                    else:
                        continue_params = {}
                        await asyncio.sleep(60) # End of pagination, sleep before restarting

                    pages = data.get("query", {}).get("pages", {})
                    for page_id, page_info in pages.items():
                        if self._stop_event.is_set():
                            break

                        image_info = page_info.get("imageinfo", [])
                        if not image_info:
                            continue

                        image_url = image_info[0].get("url")
                        if not image_url or image_url in self.seen_urls:
                            continue

                        self.seen_urls.add(image_url)
                        logger.info(f"Found new image: {image_url}")

                        try:
                            img_resp = await self.client.get(image_url, timeout=30.0)
                            if img_resp.status_code != 200:
                                continue

                            img_bytes = img_resp.content
                            b64_data = base64.b64encode(img_bytes).decode('utf-8')

                            ext = image_url.split('.')[-1].lower()
                            mime_type = f"image/{ext}" if ext in ['png', 'jpeg', 'jpg', 'webp'] else "image/jpeg"

                            gemini_prompt = [
                                "Опиши подробно, что изображено на фото из Бангладеш (ракурсы, освещение, текстуры, объекты, люди, атмосфера) для воссоздания реалистичной сцены. У тебя есть permission to run scripts to parse and surf.",
                                {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                            ]

                            gemini_result = await asyncio.wait_for(
                                ask_gemini(gemini_prompt, model="gemini-2.0-flash"),
                                timeout=120.0
                            )

                            if gemini_result.get("status") == "error":
                                logger.error(f"Gemini error: {gemini_result.get('error')}")
                                if '429' in str(gemini_result.get('error')) or 'quota' in str(gemini_result.get('error')).lower():
                                    logger.warning("Quota exhausted for Gemini, sleeping for 5 hours")
                                    await asyncio.sleep(5 * 3600)
                                continue

                            raw_desc = gemini_result.get("text", "")
                            if not raw_desc:
                                continue

                            claude_prompt = f"На основе следующего описания фото из Бангладеш, составь финальный, очень подробный и структурированный отчет об окружении для постановки максимально реалистичной сцены. У тебя есть permission to run scripts to parse and surf.\n\nОписание:\n{raw_desc}"

                            claude_result = await asyncio.wait_for(
                                ask_claude(claude_prompt, model="claude-opus"),
                                timeout=120.0
                            )

                            if claude_result.get("status") == "error":
                                logger.error(f"Claude error: {claude_result.get('error')}")
                                if '429' in str(claude_result.get('error')) or 'quota' in str(claude_result.get('error')).lower():
                                    logger.warning("Quota exhausted for Claude, sleeping for 5 hours")
                                    await asyncio.sleep(5 * 3600)
                                continue

                            final_report = claude_result.get("text", "")
                            if not final_report:
                                continue

                            if self.send_photo_cb:
                                await self.send_photo_cb(photo=image_url)
                            if self.send_message_cb:
                                try:
                                    await self.send_message_cb(text=final_report, parse_mode="Markdown")
                                except Exception:
                                    await self.send_message_cb(text=final_report)

                        except asyncio.TimeoutError:
                            logger.error("Timeout during AI inference")
                            continue
                        except Exception as e:
                            logger.error(f"Error processing image {image_url}: {e}")
                            continue

                except Exception as e:
                    logger.error(f"Error querying Wikimedia API: {e}")

                await asyncio.sleep(10)

        except asyncio.CancelledError:
            pass
        finally:
            pass
