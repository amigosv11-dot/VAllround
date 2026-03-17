import os, sys, time, datetime, json
from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter
from quota_manager import QuotaManager
from google import genai
from google.genai import types
from dotenv import load_dotenv

# --- НАСТРОЙКИ ---
PROJECT_ID = "vallround"
MODEL_NAME = "gemini-3-flash-preview" # Твоя верная модель

def process_tasks(prefix):
    # Универсальный путь к .env
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env_path = os.path.join(base_dir, "cloud", ".env")
    load_dotenv(env_path)
    
    db = firestore.Client(project=PROJECT_ID)
    qm = QuotaManager()
    
    key_suffix = "_2" if prefix == "flash2" else ""
    api_key = os.getenv(f"GEMINI_API_KEY{key_suffix}")
    
    if not api_key:
        print(f"❌ [{prefix}] API ключ не найден в {env_path}")
        return
    
    client = genai.Client(api_key=api_key)
    
    batch_size = 5
    print(f"[*] {prefix}: Поиск задач в Firestore...")
    query = db.collection("parsing_history").where(filter=FieldFilter("ocr_pending", "==", 1)).limit(batch_size)
    docs = query.get()
    
    if not docs:
        print(f"[*] {prefix}: Задач нет.")
        return

    tasks = []
    contents = []
    
    for doc in docs:
        if not qm.can_process(prefix): 
            print(f"🛑 {prefix}: Стоп-кран квот!")
            break
            
        data = doc.to_dict()
        file_path = data.get("local_path")
        
        if file_path and os.path.exists(file_path):
            print(f"  > Файл: {os.path.basename(file_path)}")
            with open(file_path, "rb") as f:
                pdf_data = f.read()
            
            contents.append(types.Part.from_bytes(data=pdf_data, mime_type="application/pdf"))
            tasks.append(doc)
        else:
            print(f"  ⚠️ Не найден: {file_path}")
            doc.reference.update({"ocr_pending": 0, "status": "error_file_not_found"})

    if not contents: return

    try:
        print(f"[*] {prefix}: Отправка {len(contents)} файлов в {MODEL_NAME}...")
        prompt = "Это пачка инженерных документов. Для КАЖДОГО документа извлеки KKS коды, названия оборудования и связи. Верни результат в формате JSON массива."
        
        response = client.models.generate_content(
            model=MODEL_NAME,
            contents=contents + [prompt],
            config=types.GenerateContentConfig(
                response_mime_type="application/json"
            )
        )
        
        results_list = json.loads(response.text)
        
        for i, doc in enumerate(tasks):
            res_text = json.dumps(results_list[i]) if i < len(results_list) else "{}"
            doc.reference.update({
                "ocr_result": res_text,
                "ocr_pending": 0,
                "status": "completed",
                "processed_at": firestore.SERVER_TIMESTAMP
            })
            print(f"  ✅ Готово: {doc.id}")
        
        qm.consume(prefix, tokens=response.usage_metadata.total_token_count)

    except Exception as e:
        print(f"🚨 Ошибка API: {e}")
        for doc in tasks:
            doc.reference.update({"status": "failed", "error": str(e)})

if __name__ == "__main__":
    prefix = os.getenv("HARVESTER_ACCOUNT_PREFIX", "flash1")
    print(f"🤖 Запуск Flash Harvester ({prefix}) | Модель: {MODEL_NAME}")
    while True:
        try: 
            process_tasks(prefix)
        except Exception as e:
            print(f"💥 Сбой: {e}")
        time.sleep(30)
