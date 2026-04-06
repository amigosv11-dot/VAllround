import asyncio
import logging
import os
from datetime import datetime, timezone
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini

logger = logging.getLogger(__name__)

# Готовые промпты для парсинга/серфинга
PROMPTS = [
    "Найди и проанализируй последние новости о развитии ИИ за эту неделю.",
    "Сделай сводку по изменениям на рынках криптовалют.",
    "Найди интересные статьи по оптимизации Python кода и сделай краткое саммари.",
    "Проанализируй тренды в веб-дизайне на 2025 год."
]

class ParserDaemon:
    def __init__(self):
        self.running = False
        self.task = None
        self.quota_exhausted_claude = False
        self.quota_exhausted_gemini = False

    async def start(self):
        if self.running:
            return
        self.running = True
        self.quota_exhausted_claude = False
        self.quota_exhausted_gemini = False
        self.task = asyncio.create_task(self._run_loop())
        logger.info("[DAEMON] Запущен автоматический парсинг.")

    async def stop(self):
        if not self.running:
            return
        self.running = False
        if self.task:
            self.task.cancel()
        logger.info("[DAEMON] Автоматический парсинг остановлен.")

    async def _run_loop(self):
        # Цикл работает бесконечно пока включен демон
        while self.running:
            logger.info("[DAEMON] Начинаю новый цикл парсинга.")
            # Сбрасываем флаги квот в начале нового цикла
            self.quota_exhausted_claude = False
            self.quota_exhausted_gemini = False

            for prompt in PROMPTS:
                if not self.running:
                    break

                # Opus task
                if not self.quota_exhausted_claude:
                    try:
                        logger.info(f"[DAEMON] Запрос к Claude (Opus): {prompt[:50]}...")
                        # Ожидаем ответ максимум 60 секунд (зависание)
                        result = await asyncio.wait_for(
                            ask_claude(prompt, model="claude-opus"),
                            timeout=60.0
                        )
                        status = result.get("status")
                        if status == "error":
                            error_msg = result.get("error", "").lower()
                            if "quota" in error_msg or "429" in error_msg or "rate limit" in error_msg:
                                logger.warning("[DAEMON] Claude квота исчерпана.")
                                self.quota_exhausted_claude = True
                        else:
                            logger.info("[DAEMON] Claude успешно ответил.")
                    except asyncio.TimeoutError:
                        logger.error("[DAEMON] Зависание Claude! Таймаут.")
                        # Даем разрешения на запуск скриптам (себе) в случае зависания
                        try:
                            script_path = os.path.abspath(__file__)
                            os.chmod(script_path, 0o755)
                            logger.info(f"[DAEMON] Разрешения на выполнение выданы для {script_path}")
                        except Exception as e:
                            logger.error(f"[DAEMON] Ошибка при смене прав: {e}")
                    except Exception as e:
                        logger.error(f"[DAEMON] Ошибка при работе с Claude: {e}")

                # Gemini (Flash) task
                if not self.quota_exhausted_gemini:
                    try:
                        logger.info(f"[DAEMON] Запрос к Gemini (Flash): {prompt[:50]}...")
                        # Ожидаем ответ максимум 60 секунд (зависание)
                        result = await asyncio.wait_for(
                            ask_gemini(prompt, model="gemini-2.0-flash"),
                            timeout=60.0
                        )
                        status = result.get("status")
                        if status == "error":
                            error_msg = result.get("error", "").lower()
                            if "quota" in error_msg or "429" in error_msg or "rate limit" in error_msg or "exhausted" in error_msg:
                                logger.warning("[DAEMON] Gemini квота исчерпана.")
                                self.quota_exhausted_gemini = True
                        else:
                            logger.info("[DAEMON] Gemini успешно ответил.")
                    except asyncio.TimeoutError:
                        logger.error("[DAEMON] Зависание Gemini! Таймаут.")
                        try:
                            script_path = os.path.abspath(__file__)
                            os.chmod(script_path, 0o755)
                            logger.info(f"[DAEMON] Разрешения на выполнение выданы для {script_path}")
                        except Exception as e:
                            logger.error(f"[DAEMON] Ошибка при смене прав: {e}")
                    except Exception as e:
                        logger.error(f"[DAEMON] Ошибка при работе с Gemini: {e}")

                # Если обе квоты исчерпаны, прерываем текущий цикл перебора промптов
                if self.quota_exhausted_claude and self.quota_exhausted_gemini:
                    logger.warning("[DAEMON] Квоты обеих моделей исчерпаны, жду следующего цикла.")
                    break

                # Небольшая пауза между запросами (если не отменена задача)
                if self.running:
                    await asyncio.sleep(10)

            # Пауза 5 часов перед следующим циклом (если демон не остановлен)
            if self.running:
                logger.info("[DAEMON] Цикл завершен. Ожидание 5 часов...")
                try:
                    await asyncio.sleep(5 * 3600)
                except asyncio.CancelledError:
                    break

daemon = ParserDaemon()
