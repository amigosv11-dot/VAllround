from google.cloud import firestore
import os
from dotenv import load_dotenv

PROJECT_ID = "vallround-fire"

def probe():
    print(f"Probing {PROJECT_ID}...")
    try:
        db = firestore.Client(project=PROJECT_ID)
        colls = db.collections()
        for c in colls:
            print(f"- Collection: {c.id}")
            # Проверим, есть ли там результаты
            res = list(c.limit(5).get())
            if res:
                print(f"  Sample: {res[0].to_dict().keys()}")
    except Exception as e:
        print(f"Error: {e}")

if __name__ == "__main__":
    probe()
