import os
from google.cloud import firestore
from dotenv import load_dotenv
from datetime import datetime

# Загружаем конфиги
load_dotenv(r"c:\Users\Владимир\Desktop\VAllround_Labs\.env")

PROJECT_ID = "vallround"

def record_activation():
    try:
        db = firestore.Client(project=PROJECT_ID)
        
        # 1. Обновляем общую историю проекта
        history_ref = db.collection("memory").document("project_history")
        
        log_entry = {
            "timestamp": datetime.now().isoformat(),
            "event": "Gemini Code Assist Activated",
            "details": "Интеграция в VS Code завершена, проект привязан.",
            "status": "success"
        }
        
        history_ref.set({
            "milestones": firestore.ArrayUnion([log_entry])
        }, merge=True)
        
        # 2. Обновляем текущий статус
        status_ref = db.collection("state").document("current_status")
        status_ref.set({
            "last_milestone": "Gemini Code Assist Activation",
            "updated_at": firestore.SERVER_TIMESTAMP,
            "ai_tools_updated": True
        }, merge=True)
        
        print(f"✅ Событие активации записано в Firestore (проект {PROJECT_ID}).")
        
    except Exception as e:
        print(f"❌ Ошибка при записи в облако: {e}")

if __name__ == "__main__":
    record_activation()
