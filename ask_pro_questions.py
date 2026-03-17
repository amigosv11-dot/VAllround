import os
from dotenv import load_dotenv
from google import genai

load_dotenv()
API_KEY = os.getenv("GEMINI_API_KEY_3")
MODEL = "models/gemini-3.1-pro-preview"
OUTPUT_PATH = r"c:\Users\Владимир\Desktop\VAllround_Labs\answer.md"

# Контекст для вопроса №2 (ваши присланные скрипты)
CONTEXT = """
Пользователь прислал несколько версий Python-скриптов для парсинга PDF через Gemini API.
Особенности скриптов:
- Используют multiprocessing, threading, queue.
- Работают с SQLite (parsing_v6.db).
- Отправляют уведомления в Telegram.
- Используют модель gemini-3.1-flash-lite-preview.
- Процесс идет через ResQueue и мониторинг.
"""
"Его ДОРАБОТАЛ флеш2 и из-за него (частично, из-за второго скрипта больше) не сработали квоты и за ночь улетело около 100 долларов со счета. А самое прекрасное - заглушка на сохранении данных... 100 в пустоту в т.ч. НЕКРЕДИТНЫХ с второго аккаунта. "

QUESTIONS = """
ТЕБЕ ПИШЕТ ПОЛЬЗОВАТЕЛЬ, ОТВЕТЬ НА 2 ВОПРОСА:
1. Как настроить работу внутри интерфейса Antigraviti (агента) работу через API Gemini (чтобы агент использовал внешний ключ)?
2. Создать свою программу (скрипт) 1 в 1 как те, что я присылал (многопоточный парсинг PDF -> SQLite -> JSON), но максимально облегченную и стабильную.
"""

def ask_gemini_pro():
    client = genai.Client(api_key=API_KEY)
    try:
        print(f"Отправка вопросов в {MODEL}...")
        response = client.models.generate_content(
            model=MODEL,
            contents=[CONTEXT, QUESTIONS]
        )
        
        content = response.text
        
        with open(OUTPUT_PATH, "w", encoding="utf-8") as f:
            f.write("# Ответ от Gemini 3.1 Pro\n\n")
            f.write(content)
            
        print(f"Ответ получен и сохранен в {OUTPUT_PATH}")
        print("\n=== СОДЕРЖАНИЕ ОТВЕТА ===\n")
        print(content)

    except Exception as e:
        print(f"Ошибка: {e}")

if __name__ == "__main__":
    ask_gemini_pro()
