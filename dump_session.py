from google.cloud import firestore
import os
import json
from dotenv import load_dotenv
from pathlib import Path

PROJECT_ID = "vallround"
ENV_PATH = Path(r"c:\Users\Владимир\Desktop\VAllround_Labs\cloud\.env")

def dump_session():
    if ENV_PATH.exists():
        load_dotenv(ENV_PATH)
    
    db = firestore.Client(project=PROJECT_ID)
    doc = db.collection("memory").document("session").get()
    
    if doc.exists:
        data = doc.to_dict()
        # Сохраним в локальный JSON, чтобы не мучаться с кодировкой принтов
        with open("cloud_session_dump.json", "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        print("MATCH: Cloud session document dumped to 'cloud_session_dump.json'")
    else:
        print("Session document not found!")

if __name__ == "__main__":
    dump_session()
