import os
import glob
import json
import time
from pathlib import Path
from dotenv import load_dotenv
load_dotenv()

# Пытаемся импортировать SDK, если он установлен
try:
    import google.generativeai as genai
except ImportError:
    print("❌ Библиотека google-generativeai не установлена. Введите 'pip install google-generativeai'")
    exit(1)

# Папка с вашими РД (мы нашли вашу папку batch_1)
BASE_DIR = Path(r"C:\Users\Владимир\Desktop\VAllround_Labs\data_batches\batch_1")

# Выбор модели
# Выберем ту самую дешевую 3 флешку (Flash-8B), она создана для гигантских батчей
MODEL_NAME = 'models/gemini-1.5-flash-8b' 
# Обычный Flash: 'models/gemini-1.5-flash'

def main():
    print(f"📂 Сканируем: {BASE_DIR}")
    pdf_files = list(BASE_DIR.rglob("*.pdf"))
    
    if not pdf_files:
        print("📭 Не найдено PDF файлов с РД!")
        return
        
    print(f"🔍 Найдено {len(pdf_files)} PDF-чертежей. Начинаем упаковку и проверку...\n")
    
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        api_key = input("🔑 Введите ваш GEMINI_API_KEY (работаем с живым сервером): ").strip()
        
    genai.configure(api_key=api_key)
    
    total_tokens = 0
    uploaded_files = {}
    
    print("--- ЭТАП 1: ЗАГРУЗКА В ОБЛАКО И ТОЧНЫЙ СЧЕТЧИК ТОКЕНОВ (ОТ САМОГО GOOGLE) ---")
    for file_path in pdf_files:
        name = file_path.name
        print(f"\n📤 Отправляем {name} ...")
        
        try:
            # 1. Сначала файл загружается в File API (бесплатно, удаляется сам через 48 часов)
            uploaded_file = genai.upload_file(path=str(file_path))
            
            # Ждем пока Google распарсит PDF на картинки/текст внутри себя
            while uploaded_file.state.name == 'PROCESSING':
                print("   ⏳ Google парсит страницы РД...", end="\r")
                time.sleep(2)
                uploaded_file = genai.get_file(uploaded_file.name)
                
            if uploaded_file.state.name == 'FAILED':
                print("   ❌ Внутренняя ошибка парсинга на сервере Google.")
                continue
                
            print(f"   ✓ Загружен! URI: {uploaded_file.uri}")
            
            # 2. ПРОЩУПЫВАЕМ ТОКЕНЫ НА ЖИВУЮ
            # Сервер сам говорит, сколько это весит по прайсу:
            model = genai.GenerativeModel(MODEL_NAME)
            response = model.count_tokens([uploaded_file, "Проанализируй этот РД."])
            
            t = response.total_tokens
            total_tokens += t
            uploaded_files[name] = (uploaded_file, t)
            
            print(f"   🧠 Официальный биллинг-вес файла: {t:,} токенов.")
            # Если токенов под 100,000 на один файл — вот оно, откуда огромные счета!
            
        except Exception as e:
            print(f"   ❌ Ошибка: {e}")

    print("\n" + "="*50)
    print("📈 ИТОГОВЫЙ БИЛЛИНГ ПРОЕКТА (по прайсу Flash-8B)")
    print("="*50)
    print(f"Суммарно токенов к оплате: {total_tokens:,}")
    
    # Прайс-лист
    cost_regular = (total_tokens / 1_000_000) * 0.0375
    cost_batch = (total_tokens / 1_000_000) * 0.01875
    
    print(f"💵 Обычный API (по запросу): ${cost_regular:.5f}")
    if total_tokens > 1000:
        print(f"💸 Огромные счета бывают, если вы по ошибке слали это в 1.5 PRO: ${(total_tokens / 1_000_000) * 1.25:.2f} 😱")
        
    print(f"📉 BATCH API (Скидка 50%):   ${cost_batch:.5f}")
    print("="*50)
    
    if not uploaded_files:
        return
        
    print("\n--- ЭТАП 2: УПАКОВКА В НАСТОЯЩИЙ JSONL ДЛЯ БАТЧА ---")
    batch_file = BASE_DIR / "my_rd_batch_request.jsonl"
    
    with open(batch_file, "w", encoding="utf-8") as f:
        for i, (fname, (uploaded, _)) in enumerate(uploaded_files.items()):
            # REST-формат для Google AI Batch API
            req = {
                "custom_id": f"job_rd_{i}",
                "method": "POST",
                "url": f"/v1beta/{MODEL_NAME}:generateContent",
                "body": {
                    "contents": [
                        {
                            "role": "user",
                            "parts": [
                                {"fileData": {"fileUri": uploaded.uri, "mimeType": uploaded.mime_type}},
                                {"text": "Проанализируй этот документ РД. Извлеки ключевые позиции."}
                            ]
                        }
                    ]
                }
            }
            f.write(json.dumps(req, ensure_ascii=False) + "\n")
            
    print(f"✅ Готово! Файл упакован: {batch_file}")
    print("Чтобы отправить этот файл на реальный 24-часовой батч-сервер (и сэкономить 50%),")
    print("вам нужно запустить скрипт загрузки Batch-задачи в API.")

if __name__ == "__main__":
    main()
