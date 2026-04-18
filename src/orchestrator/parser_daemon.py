import asyncio
import logging
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self):
        self._is_running = False
        self._main_task = None
        self._cycle_interval = 5 * 60 * 60  # 5 часов

    def start(self):
        if self._is_running:
            return
        self._is_running = True
        self._main_task = asyncio.create_task(self._run_loop())
        logger.info("[DAEMON] Запуск парсинга инициирован.")

    def stop(self):
        if not self._is_running:
            return
        self._is_running = False
        if self._main_task:
            self._main_task.cancel()
            self._main_task = None
        logger.info("[DAEMON] Парсинг остановлен.")

    async def _run_loop(self):
        while self._is_running:
            logger.info("[DAEMON] Начало нового цикла парсинга.")

            # Запускаем задачи для Claude и Gemini одновременно
            task_claude = asyncio.create_task(self._run_model_worker("claude"))
            task_gemini = asyncio.create_task(self._run_model_worker("gemini"))

            await asyncio.gather(task_claude, task_gemini, return_exceptions=True)

            logger.info(f"[DAEMON] Цикл завершен. Ожидание {self._cycle_interval} секунд до следующего.")
            try:
                await asyncio.sleep(self._cycle_interval)
            except asyncio.CancelledError:
                break

    async def _run_model_worker(self, model_type: str):
        prompt = (
            "Задание: парсинг и серфинг. "
            "Тебе дано разрешение на запуск скриптов для получения и анализа данных. "
            "Проведи глубокий анализ и предоставь результаты."
        )

        while self._is_running:
            try:
                if model_type == "claude":
                    # Оборачиваем вызов в timeout
                    response = await asyncio.wait_for(
                        ask_claude(question=prompt, model="claude-3-opus-20240229"),
                        timeout=300
                    )
                elif model_type == "gemini":
                    # Оборачиваем вызов в timeout
                    response = await asyncio.wait_for(
                        ask_gemini(question=prompt, model="gemini-2.0-flash"),
                        timeout=300
                    )

                # Проверяем на ошибки и квоты
                if response.get("status") == "error":
                    error_text = str(response.get("error", "")).lower()
                    if "quota" in error_text or "429" in error_text:
                        logger.warning(f"[DAEMON] Квота исчерпана для {model_type}. Завершение работы воркера в текущем цикле.")
                        break
                    else:
                        logger.error(f"[DAEMON] Ошибка при запросе {model_type}: {response.get('error')}")
                        await asyncio.sleep(10) # пауза перед повтором при другой ошибке
                        continue

                logger.info(f"[DAEMON] Успешный запрос {model_type}. Длина ответа: {len(response.get('text', ''))}")
                await asyncio.sleep(5) # Небольшая пауза между запросами

            except asyncio.TimeoutError:
                logger.warning(f"[DAEMON] Запрос {model_type} повис (таймаут). Перезапуск...")
                continue
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"[DAEMON] Непредвиденная ошибка в воркере {model_type}: {e}")
                await asyncio.sleep(10)

daemon = ParserDaemon()
