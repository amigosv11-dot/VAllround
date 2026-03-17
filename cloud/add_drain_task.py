import os
from google.cloud import firestore
from dotenv import load_dotenv

# Загружаем конфиги
load_dotenv(r"c:\Users\Владимир\Desktop\VAllround_Labs\.env")

PROJECT_ID = "vallround"

def add_drain_task():
    try:
        db = firestore.Client(project=PROJECT_ID)
        doc_ref = db.collection("state").document("active_tasks")
        doc = doc_ref.get()
        
        tasks = []
        if doc.exists:
            tasks = doc.to_dict().get("задачи", [])
        
        # Генерируем новый ID
        new_id = 1
        if tasks:
            ids = [t.get('id', 0) for t in tasks if isinstance(t.get('id'), int)]
            if ids:
                new_id = max(ids) + 1
        
        new_task = {
            "id": new_id,
            "задача": "Drain credits: Run Skills Boost labs (35 expiring soon, 300+ total)",
            "исполнитель": "Владимир",
            "статус": "в работе"
        }
        
        tasks.append(new_task)
        doc_ref.set({"задачи": tasks}, merge=True)
        print(f"✅ Задача #{new_id} добавлена в облако.")
        
    except Exception as e:
        print(f"❌ Ошибка при добавлении задачи: {e}")

if __name__ == "__main__":
    add_drain_task()
