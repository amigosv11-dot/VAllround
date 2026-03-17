from google.cloud import firestore
import os
from dotenv import load_dotenv
from pathlib import Path

PROJECT_ID = "vallround"
ENV_PATH = Path(r"c:\Users\Владимир\Desktop\VAllround_Labs\cloud\.env")

def diagnose_parsing_history():
    if ENV_PATH.exists():
        load_dotenv(ENV_PATH)
    
    db = firestore.Client(project=PROJECT_ID)
    collection_ref = db.collection("parsing_history")
    
    # Пытаемся найти хотя бы один документ с результатом
    print("Searching for documents with ocr_result...")
    docs_with_result = collection_ref.where("ocr_result", "!=", "").limit(10).get()
    
    if not docs_with_result:
        print("No documents found with a non-empty ocr_result field using '!=' filter.")
        # Попробуем найти те, у кого статус 'completed'
        print("Searching for documents with status == 'completed'...")
        docs_completed = collection_ref.where("status", "==", "completed").limit(10).get()
        if not docs_completed:
            print("No documents found with status == 'completed'.")
        else:
            print(f"Found {len(docs_completed)} documents with status == 'completed'.")
            for doc in docs_completed:
                print(f"ID: {doc.id}, Keys: {list(doc.to_dict().keys())}")
                if "ocr_result" in doc.to_dict():
                    print("ocr_result is present!")
                else:
                    print("ocr_result is missing!")
    else:
        print(f"Found {len(docs_with_result)} documents with ocr_result.")

if __name__ == "__main__":
    diagnose_parsing_history()
