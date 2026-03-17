import os
import json
import time
from dotenv import load_dotenv
from google import genai
from google.genai import types

# Пути
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, 'cloud', '.env'))

# Мои модули
import sys
sys.path.append(os.path.join(BASE_DIR, 'cloud'))
from quota_manager import QuotaManager

def run_pro_ocr(pdf_path: str):
    """Ручной запуск парсинга через элитную модель Gemini 1.5 Pro"""
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        print("❌ ОШИБКА: GEMINI_API_KEY не найден в .env")
        return

    qm = QuotaManager()
    model_id = "g3.1_pro" # Gemini 1.5 Pro

    if not qm.can_process(model_id):
        print(f"❌ Лимит для {model_id} исчерпан или превышен общий бюджет!")
        return

    print(f"🚀 Запуск элитного парсинга (Gemini 1.5 Pro) для: {pdf_path}")
    client = genai.Client(api_key=api_key)
    
    try:
        # 1. Загрузка
        uploaded_file = client.files.upload(file=pdf_path)
        
        prompt = """
        Вы - ведущий инженер по системам АЭС. 
        Проведите глубокий анализ этого чертежа/документа.
        Извлеките все KKS-коды с описанием и привязкой к помещениям.
        Формат: JSON с полями 'kks_codes' (массив объектов: code, description, room) и 'document_type'.
        """
        
        # 2. Генерация
        response = client.models.generate_content(
            model='gemini-1.5-pro', # Используем Pro
            contents=[uploaded_file, prompt],
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.1,
            ),
        )
        
        # 3. Удаление временного файла
        client.files.delete(name=uploaded_file.name)
        
        # 4. Результат
        result = json.loads(response.text)
        tokens = response.usage_metadata.total_token_count if response.usage_metadata else 5000
        
        # 5. Списание квоты
        qm.consume(model_id, tokens=tokens)
        
        # 6. Сохранение
        output_file = f"manual_pro_result_{int(time.time())}.json"
        with open(output_file, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=4)
            
        print(f"✅ Готово! Результат сохранен в {output_file}")
        print(f"💰 Использовано токенов: {tokens}")
        print(f"📊 Остаток лимита Pro: {qm.get_stats()['models'][model_id]['remaining_rpd']}")

    except Exception as e:
        print(f"❌ Критическая ошибка: {e}")

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Ручной Pro OCR")
    parser.add_argument("file", help="Путь к PDF файлу")
    args = parser.parse_args()
    
    if os.path.exists(args.file):
        run_pro_ocr(args.file)
    else:
        print(f"❌ Файл не найден: {args.file}")
