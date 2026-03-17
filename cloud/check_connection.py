import os
import time
from google.cloud import firestore
from dotenv import load_dotenv

load_dotenv('cloud/.env')
PROJECT_ID = "vallround"

def check():
    print(f"🔍 Проверка связи с Google Cloud (Проект: {PROJECT_ID})...")
    
    if os.getenv("PROXY_URL"):
        os.environ["HTTP_PROXY"] = os.getenv("PROXY_URL")
        os.environ["HTTPS_PROXY"] = os.getenv("PROXY_URL")
        print(f"🌐 Используется прокси: {os.getenv('PROXY_URL')}")
    else:
        print("⚠️ Прокси не задан. Пытаюсь напрямую...")

    try:
        db = firestore.Client(project=PROJECT_ID)
        # Пробуем прочитать тестовый документ
        print("📡 Подключение к Firestore...")
        doc_ref = db.collection("state").document("remote_control")
        doc = doc_ref.get()
        if doc.exists:
            data = doc.to_dict()
            print(f"✅ Успех! Связь с облаком есть.")
            print(f"📡 Статус сигнала: requested_start = {data.get('requested_start')}")
        else:
            print("❌ Документ remote_control не найден, но связь есть.")
    except Exception as e:
        print(f"❌ Ошибка подключения: {e}")
        print("\n💡 СОВЕТ: Если вы на работе/дома с плохим Wi-Fi, пропишите 'PROXY_URL' в файле cloud/.env")

if __name__ == "__main__":
    check()
