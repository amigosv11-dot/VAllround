import asyncio
import logging
import httpx
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self):
        self._stop_event = asyncio.Event()
        self._task = None
        self._gsroffset = 0

    async def start(self):
        """Starts the background parser loop."""
        if self._task and not self._task.done():
            logger.warning("[ParserDaemon] Already running.")
            return

        self._stop_event.clear()
        self._task = asyncio.create_task(self._run_loop())
        logger.info("[ParserDaemon] Started.")

    async def stop(self):
        """Stops the background parser loop gracefully."""
        if not self._task or self._task.done():
            logger.warning("[ParserDaemon] Not running.")
            return

        logger.info("[ParserDaemon] Stopping...")
        self._stop_event.set()
        await self._task
        self._task = None
        logger.info("[ParserDaemon] Stopped.")

    async def _run_loop(self):
        """Main loop that runs periodically."""
        while not self._stop_event.is_set():
            logger.info("[ParserDaemon] Cycle started.")

            # Execute parsing tasks here until exhausted
            await self._process_tasks()

            logger.info("[ParserDaemon] Cycle ended. Sleeping for 5 hours.")

            # Wait for 5 hours or until stop event is set
            try:
                # Wait 5 hours, checking stop_event periodically to allow fast exit
                # or we can use wait_for on the event.
                await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                break # If event is set, we break out
            except asyncio.TimeoutError:
                continue # Timeout means 5 hours passed, start next cycle

    async def _fetch_wikimedia_images(self) -> str:
        """Fetches images from Wikimedia Commons for multimodal context."""
        url = "https://commons.wikimedia.org/w/api.php"
        params = {
            "action": "query",
            "generator": "search",
            "gsrsearch": "filetype:bitmap",
            "gsrlimit": "2",
            "gsroffset": str(self._gsroffset),
            "prop": "imageinfo",
            "iiprop": "url|extmetadata",
            "format": "json"
        }
        try:
            async with httpx.AsyncClient() as client:
                resp = await client.get(url, params=params, timeout=10.0)
                resp.raise_for_status()
                data = resp.json()
                pages = data.get("query", {}).get("pages", {})

                image_contexts = []
                for page_id, page_data in pages.items():
                    imageinfo = page_data.get("imageinfo", [{}])[0]
                    img_url = imageinfo.get("url")
                    if img_url:
                        image_contexts.append(f"Image URL: {img_url}")

                # Advance offset to avoid polling identical data
                if "continue" in data:
                    self._gsroffset = data["continue"].get("gsroffset", self._gsroffset + 2)
                else:
                    self._gsroffset += 2

                if image_contexts:
                    return "\nДополнительный визуальный контекст из Wikimedia:\n" + "\n".join(image_contexts)
        except Exception as e:
            logger.error(f"[ParserDaemon] Error fetching from Wikimedia: {e}")
        return ""

    async def _process_tasks(self):
        """Process tasks using Claude and Gemini until quotas are exhausted."""
        prompt_prefix = "Тебе дано разрешение на запуск скриптов... "

        # We loop requests until either exhausted (429 rate limit or quota err) or error.
        # Track active models
        active_models = [
            {"model_fn": ask_claude, "model": "claude-3-opus-20240229", "is_vision": False},
            {"model_fn": ask_gemini, "model": "gemini-2.0-flash", "is_vision": True}
        ]

        while active_models and not self._stop_event.is_set():
            models_to_keep = []

            for task in active_models:
                if self._stop_event.is_set():
                    break

                model_fn = task["model_fn"]
                model = task["model"]
                is_vision = task["is_vision"]

                # Update context per request if vision
                if is_vision:
                    media_context = await self._fetch_wikimedia_images()
                    prompt = prompt_prefix + f"Проанализируй визуальные данные и выполни серфинг.{media_context}"
                else:
                    prompt = prompt_prefix + "Выполни парсинг и серфинг по текущим задачам."

                # Add a retry loop for timeout hangs
                success_or_exhausted = False
                while not success_or_exhausted and not self._stop_event.is_set():
                    try:
                        logger.info(f"[ParserDaemon] Requesting {model}...")

                        # Wrap with wait_for to restart if hanging
                        result = await asyncio.wait_for(
                            model_fn(prompt, model=model),
                            timeout=300
                        )

                        status = result.get('status')
                        logger.info(f"[ParserDaemon] {model} response status: {status}")

                        if status == 'error':
                            error_msg = result.get('error', '').lower()
                            logger.error(f"[ParserDaemon] Error from {model}: {error_msg}")
                            # Assuming 429, 'quota', 'rate limit' indicate exhaustion
                            if '429' in error_msg or 'quota' in error_msg or 'rate limit' in error_msg or 'exhausted' in error_msg:
                                logger.info(f"[ParserDaemon] Quota exhausted for {model}. Removing from active models.")
                                success_or_exhausted = True # Move on, and remove from active list (by not appending to models_to_keep)
                            else:
                                # Other error, keep trying but break inner loop to proceed with other models
                                logger.warning(f"[ParserDaemon] Non-quota error for {model}. Will retry in next cycle.")
                                success_or_exhausted = True
                                models_to_keep.append(task)
                        else:
                            # Success, we can request again next loop iteration
                            success_or_exhausted = True
                            models_to_keep.append(task)

                    except asyncio.TimeoutError:
                        logger.error(f"[ParserDaemon] Timeout waiting for {model}. Restarting task immediately.")
                        # Do not set success_or_exhausted to True, so while loop repeats
                        continue
                    except Exception as e:
                        logger.error(f"[ParserDaemon] Unexpected error with {model}: {e}")
                        success_or_exhausted = True # Escape retry loop on unknown exceptions
                        models_to_keep.append(task) # Still try again next time maybe?

            # Update active models list for next pass
            active_models = models_to_keep
