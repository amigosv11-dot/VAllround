import asyncio
import logging
import httpx
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, output_callback=None):
        self.output_callback = output_callback
        self._stop_event = asyncio.Event()
        self._task = None
        self.client = None
        self.seen_urls = set()

    async def start(self):
        self._stop_event.clear()
        if getattr(self, 'client', None) and self.client.is_closed:
            self.client = httpx.AsyncClient(timeout=30.0)
        elif self.client is None:
            self.client = httpx.AsyncClient(timeout=30.0)

        if self._task is None:
            self._task = asyncio.create_task(self._loop())

    async def stop(self):
        self._stop_event.set()
        if self._task:
            try:
                # Let the loop exit naturally
                await asyncio.sleep(0)
            except Exception:
                pass
            self._task = None

        if self.client and not self.client.is_closed:
            await self.client.aclose()

    async def _send_output(self, text):
        if self.output_callback:
            try:
                await self.output_callback(text)
            except Exception as e:
                logger.error(f"Callback error: {e}")

    async def _loop(self):
        try:
            url = "https://commons.wikimedia.org/w/api.php"
            params = {
                "action": "query",
                "generator": "search",
                "gsrsearch": "nature",
                "gsrnamespace": "6",
                "prop": "imageinfo",
                "iiprop": "url",
                "format": "json"
            }
            headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}

            while not self._stop_event.is_set():
                try:
                    resp = await self.client.get(url, params=params, headers=headers, timeout=30.0)
                    resp.raise_for_status()
                    data = resp.json()

                    if not data:
                        await asyncio.sleep(60)
                        continue

                    if 'continue' in data:
                        params.update(data['continue'])

                    pages = data.get('query', {}).get('pages', {})
                    if not pages:
                        await asyncio.sleep(60)
                        continue

                    for page_id, page_data in pages.items():
                        if self._stop_event.is_set():
                            break

                        image_info = page_data.get('imageinfo', [{}])[0]
                        image_url = image_info.get('url', '')

                        if not image_url:
                            continue

                        # explicitly validate file extensions
                        if not any(image_url.lower().endswith(ext) for ext in ['.jpg', '.jpeg', '.png', '.webp']):
                            continue

                        if image_url in self.seen_urls:
                            continue

                        self.seen_urls.add(image_url)

                        prompt = "Parse this image and provide insights. You have permission to run scripts to parse and surf."

                        try:
                            # 1. Ask Claude
                            try:
                                claude_resp = await asyncio.wait_for(
                                    ask_claude(f"{prompt} Image: {image_url}", model="claude-3-opus-20240229"),
                                    timeout=120.0
                                )
                                if claude_resp and 'text' in claude_resp and claude_resp['text']:
                                    await self._send_output(f"Claude: {claude_resp['text']}")
                            except asyncio.TimeoutError:
                                logger.error("Claude request timed out.")
                                await self._send_output("Claude timed out, restarting task...")
                                continue

                            # Let's download the image to base64 it for Gemini
                            img_resp = await self.client.get(image_url, timeout=30.0)
                            if img_resp.status_code == 200:
                                import base64
                                b64_data = base64.b64encode(img_resp.content).decode("utf-8")
                                mime_type = "image/jpeg"
                                if image_url.lower().endswith('.png'): mime_type = "image/png"
                                elif image_url.lower().endswith('.webp'): mime_type = "image/webp"

                                gemini_input = [
                                    prompt,
                                    {"inline_data": {"mime_type": mime_type, "data": b64_data}}
                                ]
                                try:
                                    gemini_resp = await asyncio.wait_for(
                                        ask_gemini(gemini_input, model="gemini-2.0-flash"),
                                        timeout=120.0
                                    )
                                    if gemini_resp and 'text' in gemini_resp and gemini_resp['text']:
                                        await self._send_output(f"Gemini: {gemini_resp['text']}")
                                except asyncio.TimeoutError:
                                    logger.error("Gemini request timed out.")
                                    await self._send_output("Gemini timed out, restarting task...")
                                    continue

                        except Exception as e:
                            error_str = str(e).lower()
                            if '429' in error_str or 'quota' in error_str:
                                await self._send_output("Quota exceeded. Sleeping for 5 hours.")
                                try:
                                    await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                                except asyncio.TimeoutError:
                                    pass
                            else:
                                logger.error(f"Error processing image: {e}")

                        await asyncio.sleep(5) # Delay between items

                    await asyncio.sleep(60) # Delay between pages

                except Exception as e:
                    error_str = str(e).lower()
                    if '429' in error_str or 'quota' in error_str:
                        await self._send_output("Quota exceeded. Sleeping for 5 hours.")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                        except asyncio.TimeoutError:
                            pass
                    else:
                        logger.error(f"Loop error: {e}")
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=60)
                        except asyncio.TimeoutError:
                            pass
        finally:
            await self._send_output("Parser daemon stopped.")
