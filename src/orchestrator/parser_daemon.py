import asyncio
import logging
from src.worker.claude_worker import ask_claude
from src.worker.vision import ask_gemini, VISION_MODEL

logger = logging.getLogger(__name__)

class ParserDaemon:
    def __init__(self, send_message_callback):
        self.send_message = send_message_callback
        self._stop_event = asyncio.Event()
        self._stop_event.set() # stopped initially
        self._task = None

    async def start(self):
        if not self._stop_event.is_set():
            await self.send_message("Парсер уже запущен.")
            return

        self._stop_event.clear()
        self._task = asyncio.create_task(self._run_loop())
        await self.send_message("Демон парсера запущен.")

    async def stop(self):
        if self._stop_event.is_set():
            await self.send_message("Парсер не запущен.")
            return

        self._stop_event.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        await self.send_message("Демон парсера остановлен.")

    async def _run_loop(self):
        # We use Claude Opus, Gemini, and Flash
        models = [
            ("claude-3-opus-20240229", ask_claude),
            (VISION_MODEL, ask_gemini),
            ("gemini-1.5-flash", ask_gemini)
        ]

        while not self._stop_event.is_set():
            for model_name, ask_func in models:
                if self._stop_event.is_set():
                    break

                prompt = (
                    "Тебе дано разрешение на запуск скриптов. "
                    "Пожалуйста, выполни парсинг или серфинг по текущим задачам. "
                    "Собери необходимую информацию и предоставь отчет."
                )

                try:
                    await self.send_message(f"Отправка задачи парсинга/серфинга модели {model_name}...")


                    response = await asyncio.wait_for(ask_func(question=prompt, model=model_name), timeout=300)

                    if isinstance(response, str):
                        status = "ok"
                        text = response
                        error_msg = ""
                    else:
                        status = response.get("status")
                        text = response.get("text", "")
                        error_msg = str(response.get("error", ""))


                    if status == "error" and ("quota" in error_msg.lower() or "429" in error_msg):
                        await self.send_message(f"Квота исчерпана для {model_name}. Сон 5 часов.")
                        await asyncio.sleep(5 * 3600)
                    elif status == "error":
                        await self.send_message(f"Ошибка от {model_name}: {error_msg}")
                    else:
                        await self.send_message(f"Ответ от {model_name} (первые 200 символов):\n{text[:200]}...")

                except asyncio.TimeoutError:
                    await self.send_message(f"Задача для {model_name} зависла (таймаут). Перезапуск...")
                    continue
                except asyncio.CancelledError:
                    break
                except Exception as e:
                    logger.error(f"Error in parser daemon loop: {e}")
                    await self.send_message(f"Непредвиденная ошибка: {e}")

                await asyncio.sleep(10) # небольшая задержка перед следующей моделью
