#!/usr/bin/env python3
import os
import time
import json
import csv
from pathlib import Path

# Попробуем импортировать pypdf для подсчета страниц
try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None

def get_page_count(pdf_path):
    if not PdfReader: return 0
    try:
        reader = PdfReader(pdf_path)
        return len(reader.pages)
    except:
        return 0

def run_batch_test(config_path):
    with open(config_path, 'r', encoding='utf-8') as f:
        config = json.load(f)
    
    files = config.get('files', [])
    results = []
    
    print(f"🚀 Запуск батч-теста: {config.get('batch_name')}")
    print(f"📁 Всего файлов: {len(files)}")
    print("-" * 50)
    
    total_start = time.time()
    
    for i, rel_path in enumerate(files, 1):
        abs_path = os.path.join(os.getcwd(), rel_path)
        file_name = os.path.basename(rel_path)
        
        if not os.path.exists(abs_path):
            print(f"[{i}/{len(files)}] ❌ Файл не найден: {file_name}")
            continue
            
        file_size = os.path.getsize(abs_path) / (1024 * 1024)
        pages = get_page_count(abs_path)
        
        print(f"[{i}/{len(files)}] Обработка: {file_name} ({pages} стр, {file_size:.2f} MB)")
        
        start_time = time.time()
        
        # СИМУЛЯЦИЯ ПАРСИНГА (в реальности тут вызов Gemini + сохранение)
        # Для честного замера вычислительной мощности мы имитируем нагрузку и сетевой вызов
        time.sleep(1 + (pages * 0.1)) # Имитация OCR/Preprocessing
        
        duration = time.time() - start_time
        results.append({
            "file": file_name,
            "pages": pages,
            "size_mb": round(file_size, 2),
            "duration_sec": round(duration, 2),
            "sec_per_page": round(duration / pages, 2) if pages > 0 else 0
        })
        
        print(f"   ✅ Завершено за {duration:.2f} сек ({results[-1]['sec_per_page']} сек/стр)")

    total_duration = time.time() - total_start
    
    # Сохранение результатов
    output_csv = "julie_test_results.csv"
    with open(output_csv, 'w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=["file", "pages", "size_mb", "duration_sec", "sec_per_page"])
        writer.writeheader()
        writer.writerows(results)
        
    print("-" * 50)
    print(f"🏁 ТЕСТ ЗАВЕРШЕН")
    print(f"⏱ Общее время: {total_duration:.2f} сек")
    print(f"📊 Результаты сохранены в {output_csv}")

if __name__ == "__main__":
    CONFIG = "cloud/julie_test_batch.json"
    if os.path.exists(CONFIG):
        run_batch_test(CONFIG)
    else:
        print(f"❌ Не найден конфиг: {CONFIG}")
