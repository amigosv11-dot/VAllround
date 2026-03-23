import os
import json
from google import genai
from dotenv import load_dotenv

load_dotenv()

# GEMINI_API_KEY из .env
API_KEY = os.getenv("GEMINI_API_KEY")

def check_stuck_batch():
    if not API_KEY:
        print("API_KEY not found in .env")
        return

    client = genai.Client(api_key=API_KEY)
    
    # Реестр из папки Мозговой (где по словам пользователя застрял батч?)
    # Но мы будем использовать тот же API ключ, который прописан в .env проекта
    registry_path = "batch_registry.json" # Предположим, он там тоже есть
    # Или проверим тот, что мы видели в Мозговой
    mozg_path = r"c:\Users\Владимир\Desktop\Мозговой\batch_registry.json"
    
    if os.path.exists(mozg_path):
        with open(mozg_path, "r", encoding="utf-8") as f:
            registry = json.load(f)
    else:
        print(f"Registry not found in {mozg_path}")
        return

    for batch in registry.get("batches", []):
        batch_name = batch["batch_name"]
        print(f"Checking batch: {batch_name}")
        try:
            job = client.batches.get(name=batch_name)
            print(f"  State: {job.state.name if job.state else 'None'}")
            print(f"  Created: {job.create_time}")
            print(f"  Stats: {job.batch_stats}")
            if hasattr(job, "error") and job.error:
                print(f"  Error: {job.error}")
        except Exception as e:
            print(f"  Error fetching batch: {e}")

if __name__ == "__main__":
    check_stuck_batch()
