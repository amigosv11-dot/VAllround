from google.cloud import firestore
import datetime
import json
import os

# Инициализация клиента Firestore
# Автоматически использует credentials из 'gcloud auth application-default login'
db = firestore.Client(project="vallround")

def load_memory(collection, document):
    """
    Загружает документ из Firestore.
    """
    try:
        doc_ref = db.collection(collection).document(document)
        doc = doc_ref.get()
        if doc.exists:
            print(f"✅ Память '{collection}/{document}' успешно загружена.")
            return doc.to_dict()
        else:
            print(f"⚠️ Документ '{collection}/{document}' не найден.")
            return None
    except Exception as e:
        print(f"❌ Ошибка при чтении из Firestore: {e}")
        return None

def save_memory(collection, document, data):
    """
    Сохраняет документ в Firestore.
    """
    try:
        doc_ref = db.collection(collection).document(document)
        doc_ref.set(data, merge=True)
        print(f"✅ Память '{collection}/{document}' успешно сохранена.")
        return True
    except Exception as e:
        print(f"❌ Ошибка при записи в Firestore: {e}")
        return False

if __name__ == "__main__":
    print("--- Тестирование подключения к Firestore ---")
    
    # 1. Читаем текущий статус (если есть)
    status = load_memory("state", "current_status")
    if status is None:
        print("Создаем начальный статус...")
        # 2. Создаем или обновляем статус
        initial_status = {
            "last_agent": "Gemini",
            "last_date": datetime.datetime.now().isoformat(),
            "done": "GCP Инфраструктура настроена (Этап 0B)",
            "next": "Написать скрипты для работы с GCP",
            "blockers": None,
            "system_ready": True
        }
        save_memory("state", "current_status", initial_status)
        
        # Проверяем запись
        status = load_memory("state", "current_status")
        print("\nТекущий статус в Cloud Firestore:")
        print(json.dumps(status, indent=2, ensure_ascii=False))
