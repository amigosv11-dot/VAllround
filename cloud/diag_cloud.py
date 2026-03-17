import os
from google.cloud import firestore
from dotenv import load_dotenv

def diag():
    load_dotenv()
    print("--- DIAGNOSTICS START ---")
    try:
        db = firestore.Client(project="vallround")
        
        # 1. Проверка сигнала управления
        rc_ref = db.collection("state").document("remote_control")
        rc = rc_ref.get().to_dict()
        print(f"Cloud Signal (remote_control): {rc}")
        
        # 2. Проверка квот
        q_ref = db.collection("state").document("quotas")
        q = q_ref.get().to_dict()
        print(f"Cloud Quotas: {q.get('date')} | Spent: {q.get('total_spent')}")
        
        # 3. Проверка ID чатов из .env
        print(f"Local .env - Manager Token: {'OK' if os.getenv('TELEGRAM_MANAGER_TOKEN') else 'MISSING'}")
        print(f"Local .env - Chat ID: {os.getenv('TELEGRAM_CHAT_ID')}")
        print(f"Local .env - Important ID: {os.getenv('IMPORTANT_CHAT_ID')}")
        
    except Exception as e:
        print(f"Error: {e}")
    print("--- DIAGNOSTICS END ---")

if __name__ == "__main__":
    diag()
