from google.cloud import firestore
import os
from dotenv import load_dotenv
from pathlib import Path

# Попробуем разные проекты
PROJECTS = ["vallround", "vallround-fire", "vallroud"]
ENV_PATH = Path(r"c:\Users\Владимир\Desktop\VAllround_Labs\cloud\.env")

def find_data():
    if ENV_PATH.exists():
        load_dotenv(ENV_PATH)
    
    for pid in PROJECTS:
        print(f"\n--- Checking PROJECT: {pid} ---")
        try:
            db = firestore.Client(project=pid)
            collections = db.collections()
            for coll in collections:
                print(f"Collection: {coll.id}")
                # Проверяем количество документов
                # В Firestore нет прямого count() без сканирования, но мы можем проверить limit
                docs = list(coll.limit(10).get())
                print(f"  Docs found (limit 10): {len(docs)}")
                if docs:
                    for doc in docs:
                        data = doc.to_dict()
                        if "ocr_result" in data and data["ocr_result"]:
                            print(f"  !!! FOUND SUCCESSFUL OCR in ID: {doc.id} (size: {len(data['ocr_result'])})")
                            return # Stop if found
        except Exception as e:
            print(f"  Error: {e}")

if __name__ == "__main__":
    find_data()
