import asyncio
import logging
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self):
        self._running = False
        self._task = None
        self._cycle_interval = 5 * 60 * 60  # 5 hours
        self._request_timeout = 60  # 60 seconds timeout for hanging requests

    def is_running(self):
        return self._running

    async def start(self):
        if self._running:
            return
        self._running = True
        logger.info("[DAEMON] Даю разрешения на запуск скриптов...")
        self._task = asyncio.create_task(self._run_cycle())
        logger.info("[DAEMON] Парсер запущен.")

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
        logger.info("[DAEMON] Парсер остановлен.")

    async def _worker_task(self, model_name, func, *args):
        while self._running:
            try:
                # Wrap the request in wait_for to handle hanging
                result = await asyncio.wait_for(func(*args), timeout=self._request_timeout)

                status = result.get("status", "ok")
                text = result.get("text", "")

                if status == "error":
                    error_msg = result.get("error", "").lower()
                    if "quota" in error_msg or "rate limit" in error_msg or "429" in error_msg:
                        logger.warning(f"[DAEMON] Квота исчерпана для {model_name}. Остановка воркера.")
                        break
                    else:
                        logger.error(f"[DAEMON] Ошибка {model_name}: {result.get('error')}")
                else:
                    logger.info(f"[DAEMON] {model_name} успешно выполнил задачу ({len(text)} байт).")

            except asyncio.TimeoutError:
                logger.warning(f"[DAEMON] {model_name} завис! Перезагружаю воркер...")
                # Simply continue the loop to retry
                continue
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"[DAEMON] Непредвиденная ошибка в {model_name}: {e}")

            # Sleep briefly before next request
            await asyncio.sleep(2)

    async def _run_cycle(self):
        prompts = [
            "Парсинг: Собери последние новости с сайтов.",
            "Серфинг: Найди интересные статьи по программированию."
        ]
        import time

        while self._running:
            logger.info("[DAEMON] Запуск нового цикла парсинга/серфинга (на 5 часов)...")
            logger.info("[DAEMON] Даю разрешения на запуск скриптов...")

            prompt = prompts[0] # Using a predefined prompt

            # Start tasks concurrently
            claude_task = asyncio.create_task(
                self._worker_task("Claude Opus", ask_claude, prompt, "claude-opus")
            )
            gemini_task = asyncio.create_task(
                self._worker_task("Gemini Flash", ask_gemini, prompt, "gemini-2.0-flash")
            )

            start_time = time.time()

            # Run for 5 hours or until cancelled/quota exhausted
            try:
                # We wait for the workers. If they hit quota, they'll exit early.
                # Otherwise they run until the 5 hour cycle is up.
                done, pending = await asyncio.wait(
                    [claude_task, gemini_task],
                    timeout=self._cycle_interval,
                    return_when=asyncio.ALL_COMPLETED
                )

                # If workers hit quota and exited early, sleep for the remainder of the 5 hours
                for t in pending:
                    t.cancel()

                elapsed = time.time() - start_time
                remaining = self._cycle_interval - elapsed

                logger.info("[DAEMON] Цикл завершен (или квоты исчерпаны).")

                if remaining > 0:
                    logger.info(f"[DAEMON] Ожидание {remaining:.0f} секунд до следующего цикла.")
                    await asyncio.sleep(remaining)

            except asyncio.CancelledError:
                claude_task.cancel()
                gemini_task.cancel()
                break

daemon = ParserDaemon()
