
import os
import google.generativeai as genai
from dotenv import load_dotenv

load_dotenv('cloud/.env')

def test_cloud_vm_execution():
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        print("❌ Ошибка: GEMINI_API_KEY не найден.")
        return

    genai.configure(api_key=api_key)
    
    # Включаем инструмент выполнения кода
    model = genai.GenerativeModel(
        model_name="models/gemini-2.5-flash",
        tools="code_execution"
    )


    prompt = """
    Привет! Я твой локальный Оркестратор. 
    Проверь свои возможности: запусти на своей внутренней ВМ Python-код, 
    который вычислит число Пи до 10 знака и выведет системную информацию (uname).
    Верни мне результат выполнения кода.
    """

    print("📡 Отправка запроса к Gemini Flash (с Code Execution)...")
    response = model.generate_content(prompt)
    
    print("\n📝 Ответ от Джули (Flash):")
    print(response.text)

if __name__ == "__main__":
    test_cloud_vm_execution()
