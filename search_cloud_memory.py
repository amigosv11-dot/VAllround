from google.cloud import firestore
import os
from dotenv import load_dotenv
from pathlib import Path

PROJECT_ID = "vallround"
ENV_PATH = Path(r"c:\Users\Владимир\Desktop\VAllround_Labs\cloud\.env")

def check_memory():
    if ENV_PATH.exists():
        load_dotenv(ENV_PATH)
    
    db = firestore.Client(project=PROJECT_ID)
    
    collections = ["memory", "state", "agents"]
    
    for coll in collections:
        print(f"\n--- Processing {coll} ---")
        docs = db.collection(coll).get()
        for doc in docs:
            print(f"Doc ID: {doc.id}")
            data = doc.to_dict()
            # Пытаемся найти любое упоминание о вчерашнем парсинге или 50к файлах
            for k, v in data.items():
                if any(kw in str(v).lower() for kw in ["50k", "50000", "файл", "парсинг", "parsing", "error"]):
                    print(f"  MATCH in field '{k}': {str(v)[:200]}")

if __name__ == "__main__":
    check_memory()
