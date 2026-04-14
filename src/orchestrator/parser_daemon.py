import asyncio
import logging
import httpx
import os
import base64
from src.worker.claude_worker import ANTHROPIC_API_URL
from src.worker.vision import _get_next_client

logger = logging.getLogger(__name__)

async def ask_claude_vision(prompt: str, images_data: list, model: str) -> dict:
    api_key = os.getenv("ANTHROPIC_API_KEY", "")
    if not api_key:
        return {"status": "error", "error": "ANTHROPIC_API_KEY not set"}

    content = []
    for img in images_data:
        content.append({
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": img["mime_type"],
                "data": img["data"]
            }
        })
    content.append({"type": "text", "text": prompt})

    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }

    payload = {
        "model": model,
        "max_tokens": 4096,
        "messages": [{"role": "user", "content": content}]
    }

    try:
        async with httpx.AsyncClient(timeout=90.0) as client:
            resp = await client.post(ANTHROPIC_API_URL, json=payload, headers=headers)
            if resp.status_code != 200:
                return {"status": "error", "error": f"Anthropic HTTP {resp.status_code}: {resp.text[:300]}"}
            data = resp.json()
            text = data.get("content", [{}])[0].get("text", "")
            return {"status": "ok", "text": text}
    except Exception as e:
        return {"status": "error", "error": str(e)}

async def ask_gemini_vision(prompt: str, images_data: list, model: str) -> dict:
    try:
        client = _get_next_client()
        parts = [{"text": prompt}]
        for img in images_data:
            parts.append({"inline_data": {"mime_type": img["mime_type"], "data": img["data"]}})

        def _sync_call():
            return client.models.generate_content(
                model=model,
                contents=[{"role": "user", "parts": parts}]
            )

        response = await asyncio.to_thread(_sync_call)
        text = response.text if response.text else ""
        return {"status": "ok", "text": text}
    except Exception as e:
        return {"status": "error", "error": str(e)}

class ParserDaemon:
    def __init__(self):
        self._running = False
        self._task = None

    async def start(self):
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._loop())
        logger.info("ParserDaemon started")

    async def stop(self):
        if not self._running:
            return
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info("ParserDaemon stopped")

    async def fetch_wikimedia_images(self) -> list:
        url = "https://en.wikipedia.org/w/api.php"
        # Search for high quality environment photos of Bangladesh
        params = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": "filetype:bitmap incategory:\"Streets in Bangladesh\"",
            "gsrlimit": "10",
            "prop": "imageinfo",
            "iiprop": "url"
        }
        images = []
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.get(url, params=params)
                if response.status_code == 200:
                    data = response.json()
                    pages = data.get("query", {}).get("pages", {})
                    for page_id, page_info in pages.items():
                        imageinfo = page_info.get("imageinfo", [])
                        if imageinfo:
                            images.append(imageinfo[0].get("url"))
        except Exception as e:
            logger.error(f"Error fetching wikimedia images: {e}")

        # Fallback if first search fails
        if not images:
            fallback_params = {
                "action": "query",
                "format": "json",
                "generator": "search",
                "gsrsearch": "filetype:bitmap Bangladesh street market architecture",
                "gsrlimit": "10",
                "prop": "imageinfo",
                "iiprop": "url"
            }
            try:
                async with httpx.AsyncClient(timeout=30.0) as client:
                    response = await client.get(url, params=fallback_params)
                    if response.status_code == 200:
                        data = response.json()
                        pages = data.get("query", {}).get("pages", {})
                        for page_id, page_info in pages.items():
                            imageinfo = page_info.get("imageinfo", [])
                            if imageinfo:
                                images.append(imageinfo[0].get("url"))
            except Exception as e:
                pass

        return images

    async def download_images_as_base64(self, urls: list) -> list:
        images_data = []
        async with httpx.AsyncClient(timeout=30.0) as client:
            for url in urls:
                try:
                    resp = await client.get(url)
                    if resp.status_code == 200:
                        b64_data = base64.b64encode(resp.content).decode('utf-8')
                        mime_type = resp.headers.get("Content-Type", "image/jpeg")
                        images_data.append({"data": b64_data, "mime_type": mime_type})
                except Exception as e:
                    logger.error(f"Error downloading image {url}: {e}")
        return images_data

    async def run_once(self) -> dict:
        return await self._cycle()

    async def _cycle(self) -> dict:
        urls = await self.fetch_wikimedia_images()
        urls = urls[:3] # Limit to 3 to avoid payload size issues
        images_data = await self.download_images_as_base64(urls)

        prompt = (
            "Изучи следующие фотографии из Бангладеш и подробно опиши окружение "
            "для постановки сцены, максимально приближенной к реальности, "
            "учитывая ракурсы, освещение и атмосферу."
        )

        models_to_test = [
            ("claude", "claude-3-opus-20240229", ask_claude_vision),
            ("gemini", "gemini-1.5-flash", ask_gemini_vision)
        ]

        outputs = []

        for worker_name, model_id, ask_func in models_to_test:
            if not self._running and worker_name != models_to_test[0][0]: # Allow completion of at least one manual run if running is false
                break

            logger.info(f"Starting tasks for {worker_name} ({model_id})")
            try:
                # Query only once per cycle per model as requested by code review
                result = await asyncio.wait_for(ask_func(prompt, images_data, model=model_id), timeout=300)
                status = result.get("status")
                error = str(result.get("error", "")).lower()
                text = result.get("text", "")

                if status == "error":
                    logger.error(f"Error from {worker_name}: {error}")
                    outputs.append(f"❌ Ошибка {worker_name}:\n{error}")
                else:
                    logger.info(f"Received response from {worker_name}: {len(text)} chars")
                    outputs.append(f"✅ Ответ от {worker_name} ({model_id}):\n\n{text}")

            except asyncio.TimeoutError:
                logger.warning(f"Timeout (hanging query) for {worker_name} ({model_id}). Restarting...")
                outputs.append(f"❌ Ошибка {worker_name}: Timeout")
            except Exception as e:
                logger.error(f"Unexpected error for {worker_name}: {e}")
                outputs.append(f"❌ Непредвиденная ошибка {worker_name}: {e}")

        # Save output to file for background process logs
        if outputs:
            with open("bangladesh_scene_report.txt", "w") as f:
                f.write("\n\n".join(outputs))

        return {"images": urls, "results": outputs}

    async def _loop(self):
        while self._running:
            logger.info("Starting ParserDaemon cycle")
            await self._cycle()
            logger.info("ParserDaemon cycle finished. Waiting 5 hours.")

            # Wait 5 hours (5 * 3600 = 18000 seconds)
            for _ in range(18000):
                if not self._running:
                    break
                await asyncio.sleep(1)

daemon = ParserDaemon()
