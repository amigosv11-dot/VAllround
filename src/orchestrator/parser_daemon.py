import asyncio
import logging
from typing import Callable, Any

from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini, VISION_MODEL

logger = logging.getLogger(__name__)

CLAUDE_MODEL = "claude-opus" # resolves to claude-opus-4-20250514
# The memory prompt asks for "claude-3-opus-20240229", but we will use the default or "claude-opus"
# Actually, the user asked for "Опусу" (Opus). Let's use the explicit string from the context or "claude-opus".

PROMPT_TEXT = (
    "Тебе дано разрешение на запуск скриптов. "
    "Начни парсинг или сёрфинг нужных источников по своему алгоритму. "
    "Верни краткий отчет."
)

class ParserDaemon:
    def __init__(self, send_message_callback: Callable[[str], Any]):
        self.send_message_callback = send_message_callback
        self._stop_event = asyncio.Event()
        self._task = None

    async def _safe_send_message(self, text: str):
        """Отправка сообщения с разбиением на блоки по 4000 символов."""
        if not text:
            return

        chunk_size = 4000
        for i in range(0, len(text), chunk_size):
            chunk = text[i:i + chunk_size]
            try:
                if asyncio.iscoroutinefunction(self.send_message_callback):
                    await self.send_message_callback(chunk)
                else:
                    self.send_message_callback(chunk)
            except Exception as e:
                logger.error(f"[Daemon] Ошибка отправки сообщения в Telegram: {e}")

    def start(self):
        """Запуск цикла демона."""
        if self._task and not self._task.done():
            logger.info("[Daemon] Демон уже запущен.")
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._run_loop())
        logger.info("[Daemon] Запуск парсинга начат.")

    async def stop(self):
        """Остановка демона."""
        if not self._task or self._task.done():
            return

        self._stop_event.set()
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass
        logger.info("[Daemon] Парсинг остановлен.")

    async def _run_loop(self):
        """Основной цикл парсинга."""
        await self._safe_send_message("🟢 Демон парсинга запущен. Начинаю сёрфинг...")

        while not self._stop_event.is_set():
            quota_exceeded = False

            try:
                # Отправляем запрос Claude
                await self._safe_send_message(f"Отправляю задачу Claude...")
                claude_resp = await asyncio.wait_for(
                    ask_claude(PROMPT_TEXT, model="claude-opus"),
                    timeout=300
                )

                # Защитная проверка ответа
                if isinstance(claude_resp, str):
                    claude_text = claude_resp
                    claude_status = "ok"
                    claude_error = ""
                else:
                    claude_text = claude_resp.get("text", "")
                    claude_status = claude_resp.get("status", "ok")
                    claude_error = claude_resp.get("error", "")

                if claude_status == "error" and ("quota" in claude_error.lower() or "429" in claude_error):
                    quota_exceeded = True
                    await self._safe_send_message("Claude: Квота исчерпана.")
                elif claude_status == "error":
                    await self._safe_send_message(f"Claude ошибка: {claude_error}")
                else:
                    await self._safe_send_message(f"Отчет Claude:\n{claude_text}")

                if quota_exceeded:
                    raise Exception("Квота Claude исчерпана, переходим ко сну.")

                await asyncio.sleep(2) # Небольшая пауза между вызовами

                # Отправляем запрос Gemini Flash
                await self._safe_send_message(f"Отправляю задачу Gemini Flash ({VISION_MODEL})...")
                gemini_resp = await asyncio.wait_for(
                    ask_gemini(PROMPT_TEXT, model=VISION_MODEL),
                    timeout=300
                )

                if isinstance(gemini_resp, str):
                    gemini_text = gemini_resp
                    gemini_status = "ok"
                    gemini_error = ""
                else:
                    gemini_text = gemini_resp.get("text", "")
                    gemini_status = gemini_resp.get("status", "ok")
                    gemini_error = gemini_resp.get("error", "")

                if gemini_status == "error" and ("quota" in gemini_error.lower() or "429" in gemini_error):
                    quota_exceeded = True
                    await self._safe_send_message("Gemini: Квота исчерпана.")
                elif gemini_status == "error":
                    await self._safe_send_message(f"Gemini ошибка: {gemini_error}")
                else:
                    await self._safe_send_message(f"Отчет Gemini:\n{gemini_text}")

                if quota_exceeded:
                    raise Exception("Квота Gemini исчерпана, переходим ко сну.")

                # Небольшая пауза перед следующим витком внутреннего цикла, если все ок
                await asyncio.sleep(10)

            except asyncio.TimeoutError:
                await self._safe_send_message("⚠️ Запрос завис по таймауту (>300с). Прерываю и пробую снова...")
                continue
            except asyncio.CancelledError:
                break
            except Exception as e:
                err_msg = str(e)
                logger.error(f"[Daemon] Ошибка в цикле: {err_msg}")
                if "квота" in err_msg.lower() or "quota" in err_msg.lower() or "429" in err_msg:
                    # Уходим в 5-часовой сон
                    await self._safe_send_message("🔴 Квоты исчерпаны. Ухожу в спячку на 5 часов...")
                    try:
                        # 5 часов = 5 * 60 * 60 = 18000 секунд
                        await asyncio.wait_for(self._stop_event.wait(), timeout=18000)
                        # Если дождались эвента - значит кто-то вызвал stop(), прерываем
                        break
                    except asyncio.TimeoutError:
                        # Сон закончился, начинаем заново
                        await self._safe_send_message("🟢 5 часов прошло. Пробуждаюсь и продолжаю парсинг...")
                        continue
                else:
                    # Другая ошибка - пауза 60 сек и пробуем снова
                    await asyncio.sleep(60)
