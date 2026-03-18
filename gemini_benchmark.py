import os
import time
import json
import google.generativeai as genai
from pathlib import Path
from dotenv import load_dotenv

# --- CONFIG ---
load_dotenv()
API_KEY = os.getenv("GEMINI_API_KEY") # Используем первый доступный ключ
genai.configure(api_key=API_KEY)

MODEL_NAME = "models/gemini-3.1-flash-lite-preview" # Оптимально для тестов

PROMPT_TEXT = "Extract key technical metadata from this document and summarize it in 3 sentences."
PROMPT_DRAWING = "Analyze this engineering drawing. Identify key KKS codes, main equipment, and connection ports."

def benchmark_file(file_path, prompt):
    try:
        model = genai.GenerativeModel(MODEL_NAME)
        
        # Загрузка
        start_upload = time.time()
        raw_file = genai.upload_file(file_path)
        while raw_file.state.name == "PROCESSING":
            time.sleep(1)
            raw_file = genai.get_file(raw_file.name)
        upload_time = time.time() - start_upload
        
        # Генерация
        start_gen = time.time()
        response = model.generate_content([raw_file, prompt])
        gen_time = time.time() - start_gen
        
        # Токены (если поддерживается текущим SDK)
        try:
            tokens = model.count_tokens([raw_file, prompt]).total_tokens
        except:
            tokens = 0 # Зависит от версии SDK
            
        return {
            "name": os.path.basename(file_path),
            "upload_time": upload_time,
            "gen_time": gen_time,
            "total_time": upload_time + gen_time,
            "tokens": tokens,
            "status": "SUCCESS"
        }
    except Exception as e:
        return {"name": os.path.basename(file_path), "status": f"ERROR: {str(e)}"}

def run_test_suite(files, prompt, label):
    results = []
    print(f"\n[*] Starting Benchmark for {label} ({len(files)} files)...")
    for f in files:
        res = benchmark_file(str(f), prompt)
        results.append(res)
        if res["status"] == "SUCCESS":
            print(f"  [+] {res['name']} | Time: {res['total_time']:.1f}s | Tokens: {res['tokens']}")
        else:
            print(f"  [X] {res['name']} | Failed: {res['status']}")
            
    # Расчет среднего
    success_results = [r for r in results if r["status"] == "SUCCESS"]
    if not success_results: return None
    
    avg_time = sum(r["total_time"] for r in success_results) / len(success_results)
    avg_tokens = sum(r["tokens"] for r in success_results) / len(success_results)
    
    return {
        "label": label,
        "avg_time": avg_time,
        "avg_tokens": avg_tokens,
        "count": len(success_results)
    }

def main():
    # Находим файлы
    base_dir = Path(r"c:\Users\Владимир\Desktop\VAllround_Labs\data_batches\batch_1")
    all_pdfs = list(base_dir.rglob("*.pdf"))
    
    # Разделяем на "чертежи" (эл.эскизы) и "текст" (всё остальное)
    drawings = [f for f in all_pdfs if "эл.эскизы" in str(f)][:200]
    texts = [f for f in all_pdfs if "эл.эскизы" not in str(f)][:200]
    
    if not drawings and not texts:
        print("No files found to benchmark.")
        return

    report = []
    if texts:
        report.append(run_test_suite(texts, PROMPT_TEXT, "TEXT_DOCS"))
    if drawings:
        report.append(run_test_suite(drawings, PROMPT_DRAWING, "ENGINEERING_DRAWINGS"))
        
    print("\n" + "="*40)
    print("FINAL BENCHMARK REPORT")
    print("="*40)
    for r in report:
        if r:
            print(f"Category: {r['label']}")
            print(f"  - Count: {r['count']}")
            print(f"  - Avg Time: {r['avg_time']:.2f}s")
            print(f"  - Avg Tokens: {r['avg_tokens']:.0f}")
            print("-" * 15)

if __name__ == "__main__":
    main()
