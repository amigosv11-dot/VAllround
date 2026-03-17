import os
from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv()
# Конфигурация
API_KEY = os.getenv("GEMINI_API_KEY_3")
MODEL = "models/gemini-3.1-pro-preview"
FILE_PATH = r"C:\Users\Владимир\Desktop\Генплан АЭС Эль-Дабаа.pdf"
OUTPUT_PATH = r"c:\Users\Владимир\Desktop\VAllround_Labs\answer.md"

def run_query():
    client = genai.Client(api_key=API_KEY)
    
    if not os.path.exists(FILE_PATH):
        print(f"Error: File not found at {FILE_PATH}")
        return

    try:
        print(f"Чтение файла: {FILE_PATH}")
        with open(FILE_PATH, "rb") as f:
            pdf_data = f.read()

        print(f"Отправка запроса в {MODEL}... (это может занять время)")
        
        # Запрос к модели
        response = client.models.generate_content(
            model=MODEL,
            contents=[
                types.Part.from_bytes(data=pdf_data, mime_type="application/pdf"),
                "Это инженерный документ (Генплан). Извлеки весь текст, таблицы и спецификации максимально подробно. Сохрани структуру документа."
            ]
        )
        
        # Сохранение в файл
        with open(OUTPUT_PATH, "w", encoding="utf-8") as f:
            f.write("# Результат парсинга Gemini 1.5 Pro\n\n")
            f.write(f"**Файл:** {os.path.basename(FILE_PATH)}\n\n")
            f.write("---\n\n")
            f.write(response.text)
        
        print(f"Успех! Результат записан в {OUTPUT_PATH}")

    except Exception as e:
        print(f"Произошла ошибка: {e}")

if __name__ == "__main__":
    run_query()
