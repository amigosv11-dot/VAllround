
import os
import google.generativeai as genai
from dotenv import load_dotenv

load_dotenv('cloud/.env')

def parse_with_code_execution():
    api_key = os.getenv("GEMINI_API_KEY")
    genai.configure(api_key=api_key)
    
    model = genai.GenerativeModel(
        model_name="models/gemini-2.5-flash",
        tools="code_execution"
    )

    file_path = "data/test_project_1/RPR.0120.10UJA.CYA.SS.MB0001/RPR.0120.10UJA.CYA.SS.MB0001=C02 [+]/RPR.0120.10UJA.CYA.SS.MB0001=C02.pdf"
    
    if not os.path.exists(file_path):
        print(f"❌ Файл не найден: {file_path}")
        return

    print(f"📡 Загрузка файла в Gemini API: {os.path.basename(file_path)}...")
    sample_file = genai.upload_file(path=file_path)

    prompt = """
    Ты - элитный инженер-парсер. Проанализируй этот PDF-чертеж.
    Используй свой инструмент Code Execution (Python), чтобы:
    1. Извлечь весь текст из файла.
    2. Найти все KKS-коды оборудования.
    3. Выделить связи между ними (откуда-куда).
    Верни результат в формате JSON.
    """

    print("🧠 Джули думает и запускает свой Python...")
    response = model.generate_content([sample_file, prompt])
    
    print("\n📝 РЕЗУЛЬТАТ ПАРСИНГА:")
    print(response.text)
    
    # Удаляем файл из облака после теста
    genai.delete_file(sample_file.name)

if __name__ == "__main__":
    parse_with_code_execution()
