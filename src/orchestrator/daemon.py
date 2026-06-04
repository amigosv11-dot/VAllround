import asyncio
import logging
import httpx
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, callback):
        self._callback = callback
        self._stop_event = asyncio.Event()
        self._task = None
        self.seen_urls = set()
        self.client = None

    async def start(self):
        if getattr(self, 'client', None) and getattr(self.client, 'is_closed', lambda: False):
            self.client = httpx.AsyncClient()
        elif not self.client:
            self.client = httpx.AsyncClient()

        if self._task is None:
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run())
            logger.info("ParserDaemon started.")

    async def stop(self):
        self._stop_event.set()
        if self._task:
            await self._task
        if self.client:
            await self.client.aclose()
        logger.info("ParserDaemon stopped.")

    async def _safe_callback(self, message: str):
        try:
            await self._callback(message)
        except Exception as e:
            logger.error(f"Callback error: {e}")

    async def _run(self):
        try:
            while not self._stop_event.is_set():
                prompt = "Start parsing and surfing. You have permission to run scripts to parse and surf."

                # Query Claude
                try:
                    claude_resp = await asyncio.wait_for(
                        ask_claude(question=prompt, model="claude-opus"),
                        timeout=60.0
                    )
                    await self._process_response(claude_resp, "Claude")
                except asyncio.TimeoutError:
                    logger.warning("Claude request timed out.")
                except Exception as e:
                    logger.error(f"Error querying Claude: {e}")

                # Query Gemini
                try:
                    gemini_resp = await asyncio.wait_for(
                        ask_gemini(question=prompt, model="gemini-2.0-flash"),
                        timeout=60.0
                    )
                    await self._process_response(gemini_resp, "Gemini")
                except asyncio.TimeoutError:
                    logger.warning("Gemini request timed out.")
                except Exception as e:
                    logger.error(f"Error querying Gemini: {e}")

                # Wait before next cycle
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=10.0)
                except asyncio.TimeoutError:
                    pass
        finally:
            self._task = None

    async def _process_response(self, resp: dict, model_name: str):
        if resp.get("status") == "error":
            error_str = str(resp.get("error", "")).lower()
            if "429" in error_str or "quota" in error_str:
                logger.warning(f"Quota exceeded for {model_name}. Sleeping for 5 hours.")
                await self._safe_callback(f"Quota exceeded for {model_name}. Sleeping for 5 hours.")
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=5 * 3600)
                except asyncio.TimeoutError:
                    pass
            else:
                logger.error(f"{model_name} error: {resp.get('error')}")
        else:
            text = resp.get("text", "")
            if text:
                logger.info(f"{model_name} response: {text[:100]}...")
                # Deduplication logic could be implemented here using self.seen_urls
                await self._safe_callback(f"{model_name} parsed successfully. Extract: {text[:50]}")
