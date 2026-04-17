import asyncio
import logging
from telegram.ext import Application
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self):
        self.task = None
        self.running = False
        self.app = None
        self.chat_id = None
        self.cycle_interval = 5 * 3600  # 5 hours

    async def start(self, app: Application, chat_id: int):
        if self.running:
            return
        self.running = True
        self.app = app
        self.chat_id = chat_id
        self.task = asyncio.create_task(self._daemon_loop())
        logger.info("ParserDaemon started")

    async def stop(self):
        if not self.running:
            return
        self.running = False
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        logger.info("ParserDaemon stopped")

    async def _send_to_telegram(self, text: str):
        if not self.app or not self.chat_id or not text:
            return
        # Chunk messages to avoid exceeding 4096 character limit
        chunk_size = 4000
        for i in range(0, len(text), chunk_size):
            chunk = text[i:i + chunk_size]
            try:
                # Disable markdown parsing to avoid BadRequest errors from unescaped chars
                await self.app.bot.send_message(
                    chat_id=self.chat_id,
                    text=chunk,
                    parse_mode=None
                )
            except Exception as e:
                logger.error(f"Error sending message chunk to Telegram: {e}")

    async def _run_model_loop(self, model_func, model_name: str, prompt: str):
        while self.running:
            try:
                logger.info(f"Sending request to {model_name}...")

                # Wrap with 300s timeout to handle hanging requests
                result = await asyncio.wait_for(
                    model_func(prompt, model_name),
                    timeout=300
                )

                # Default status check and get text
                status = result.get("status", "error")
                error_msg = result.get("error", "")
                text = result.get("text", "")

                full_response = f"[{model_name}] Response:\n{text}"
                if error_msg:
                    full_response += f"\nError: {error_msg}"

                await self._send_to_telegram(full_response)

                # Check for quota or 429 errors to stop loop for this model in current cycle
                combined_output = (text + " " + error_msg).lower()
                if "quota" in combined_output or "429" in combined_output or status == "error":
                    if "quota" in combined_output or "429" in combined_output:
                        logger.warning(f"Quota exhausted or 429 for {model_name}. Stopping model loop.")
                        await self._send_to_telegram(f"[{model_name}] Quota exhausted or 429 error. Stopping until next cycle.")
                        break
                    else:
                        # Continue if just an ordinary error? Or break?
                        # Based on memory, break on quota/429
                        logger.warning(f"Error from {model_name}: {error_msg}")
                        # We don't break for general errors unless we want to, wait a bit
                        await asyncio.sleep(10)

            except asyncio.TimeoutError:
                logger.warning(f"Timeout (300s) for {model_name}. Restarting query.")
                await self._send_to_telegram(f"[{model_name}] Timeout. Restarting query.")
            except Exception as e:
                logger.error(f"Exception in model loop for {model_name}: {e}")
                await asyncio.sleep(10)

    async def _daemon_loop(self):
        prompt = (
            "Парси и серфи. Тебе дано разрешение на запуск скриптов для сбора и анализа данных. "
            "Собери информацию и предоставь полезный отчет."
        )

        while self.running:
            try:
                await self._send_to_telegram("🟢 Запуск цикла парсинга (5 часов)...")

                # Run both models concurrently
                claude_task = asyncio.create_task(
                    self._run_model_loop(ask_claude, "claude-3-opus-20240229", prompt)
                )
                gemini_task = asyncio.create_task(
                    self._run_model_loop(ask_gemini, "gemini-1.5-flash", prompt)
                )

                # Wait for both to finish (which happens if quota reached or daemon stopped)
                await asyncio.gather(claude_task, gemini_task)

                if not self.running:
                    break

                # Wait until the next cycle (every 5 hours)
                logger.info(f"Cycle ended. Waiting {self.cycle_interval} seconds.")
                await self._send_to_telegram("⏳ Цикл завершен (или исчерпана квота). Ожидание следующего цикла...")
                await asyncio.sleep(self.cycle_interval)

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error in daemon loop: {e}")
                await asyncio.sleep(60)

parser_daemon = ParserDaemon()
