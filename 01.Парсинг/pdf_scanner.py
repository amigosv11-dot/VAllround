import os
import csv
import json
import time
import sqlite3
from datetime import datetime
from pypdf import PdfReader

def init_db(db_name="archive_index.db"):
    """Создает базу SQLite согласно нашему 'Этапу 4: STORAGE' для сохранения связей"""
    with sqlite3.connect(db_name) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS scanned_pdfs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                filepath TEXT UNIQUE,
                filename TEXT,
                size_mb REAL,
                pages TEXT,
                scan_date DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.commit()

def main():
    start_time = time.time()
    base_dir = r"\\192.168.144.15\Archive"
    output_csv = "Перечень РД в архиве.csv"
    output_stats = "scanner_context.json"
    db_name = "archive_index.db"

    print("Инициализация базы данных SQLite...")
    init_db(db_name)

    if not os.path.exists(base_dir):
        print(f"ОШИБКА: Сетевой путь {base_dir} недоступен.")
        return

    print("Анализ корневых папок...")
    try:
        root_folders = os.listdir(base_dir)
    except Exception as e:
        print(f"Ошибка доступа к {base_dir}: {e}")
        return

    target_dirs = []
    for folder in root_folders:
        # 1. Только папки "Лот *" и "РД не по Лоту"
        if folder.startswith("Лот ") or folder == "РД не по Лоту":
            target_dirs.append(os.path.join(base_dir, folder))

    print(f"Найдено целевых корневых папок: {len(target_dirs)}")
    print("Начинаю сканирование (это может занять время)...")

    results = []
    total_size_mb = 0.0
    total_pages_count = 0
    error_files_count = 0

    for target_dir in target_dirs:
        for root, dirs, files in os.walk(target_dir):
            # 4. В пути не должно быть "арх" или "анн". 
            # Модифицируем список dirs "на лету", чтобы os.walk вообще не тратил время 
            # на проваливание в директории, которые нам не нужны.
            dirs[:] = [d for d in dirs if "арх" not in d.lower() and "анн" not in d.lower()]

            for file in files:
                file_lower = file.lower()
                
                # Ищем только PDF
                if not file_lower.endswith(".pdf"):
                    continue

                # 2. В имени должно быть "RPR.0"
                if "rpr.0" not in file_lower:
                    continue

                # 3. В имени не должно быть "о кор" или "о нап"
                if "о кор" in file_lower or "о нап" in file_lower:
                    continue

                filepath = os.path.join(root, file)
                
                # Узнаем размер файла
                try:
                    size_mb = os.path.getsize(filepath) / (1024 * 1024)
                except OSError:
                    size_mb = 0

                # Чтение количества страниц (нативно, без OCR)
                pages = "Ошибка"
                try:
                    reader = PdfReader(filepath)
                    pages = len(reader.pages)
                total_pages_count += pages
                except Exception:
                error_files_count += 1
                    pass

            total_size_mb += size_mb
                results.append([filepath, file, f"{size_mb:.2f}", pages])
                print(f"  [+] Найден: {file} | {pages} стр. | {size_mb:.2f} МБ")

    # Сохранение в БД
    print(f"\nСохранение результатов в базу {db_name}...")
    with sqlite3.connect(db_name) as conn:
        cursor = conn.cursor()
        for r in results:
            cursor.execute("""
                INSERT OR REPLACE INTO scanned_pdfs (filepath, filename, size_mb, pages)
                VALUES (?, ?, ?, ?)
            """, (r[0], r[1], float(r[2]), str(r[3])))
        conn.commit()

    print(f"Сохранение CSV: {output_csv}...")
    with open(output_csv, mode="w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f, delimiter=";")
        writer.writerow(["Путь", "Имя файла", "Размер (МБ)", "Количество страниц"])
        writer.writerows(results)

    # Сохранение контекста (Статистики) для агентов и дашборда
    execution_time = round(time.time() - start_time, 2)
    stats = {
        "scan_date": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "total_files_found": len(results),
        "total_size_mb": round(total_size_mb, 2),
        "total_pages_successfully_counted": total_pages_count,
        "files_with_errors": error_files_count,
        "execution_time_seconds": execution_time
    }
    
    with open(output_stats, "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=4)

    print(f"\nСтатистика по контексту сохранена в {output_stats}")
    print(f"Готово! Обработано релевантных файлов: {len(results)}")

if __name__ == "__main__":
    main()