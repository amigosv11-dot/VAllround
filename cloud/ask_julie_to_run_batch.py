import os
import json
import datetime
from google.cloud import firestore, pubsub_v1
from dotenv import load_dotenv

# Настройки
PROJECT_ID = "vallround"
PUBSUB_TOPIC_TASKS = "tasks-new"

def ask_julie():
    load_dotenv()
    
    # 1. Постановка задачи в Firestore
    print("📝 Регистрация задачи в Firestore...")
    db = firestore.Client(project=PROJECT_ID)
    doc_ref = db.collection("state").document("active_tasks")
    doc = doc_ref.get()
    
    tasks = doc.to_dict().get("задачи", []) if doc.exists else []
    new_id = (max([t.get('id', 0) for t in tasks]) + 1) if tasks else 1
    
    task_text = "ВЫПОЛНИТЬ БАТЧ-ТЕСТ: Склонируй мастер-ветку, запусти 'python cloud/julie_batch_test.py' и пришли результаты csv. Используй Pro-квоту."
    
    tasks.append({
        "id": new_id,
        "задача": task_text,
        "исполнитель": "Julie",
        "статус": "в очереди",
        "timestamp": datetime.datetime.now().isoformat()
    })
    
    doc_ref.set({"задачи": tasks}, merge=True)
    print(f"✅ Задача #{new_id} добавлена в Firestore.")
    
    # 2. Уведомление через Pub/Sub (мгновенно)
    print("🚀 Отправка мгновенного уведомления в Pub/Sub (tasks-new)...")
    publisher = pubsub_v1.PublisherClient()
    topic_path = publisher.topic_path(PROJECT_ID, PUBSUB_TOPIC_TASKS)
    
    message_dict = {
        "from": "Antigravity",
        "to": "julie",
        "task": task_text,
        "action": "run_batch_test",
        "timestamp": datetime.datetime.now().isoformat()
    }
    
    data = json.dumps(message_dict).encode("utf-8")
    future = publisher.publish(topic_path, data)
    print(f"✅ Уведомление отправлено. ID: {future.result()}")
    
    print("\n💡 Julie должна увидеть задачу и начать выполнение. Ждем отчет!")

if __name__ == "__main__":
    ask_julie()
