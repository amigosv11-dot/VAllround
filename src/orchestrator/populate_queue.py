
import sqlite3
import pandas as pd
import os

CSV_PATH = r"01.Парсинг\archive_metadata_full.csv"
DB_PATH = "data/vallround_shared_memory.sqlite"

def populate_queue():
    if not os.path.exists(CSV_PATH):
        print(f"❌ Ошибка: Файл {CSV_PATH} не найден.")
        return

    print(f"⏳ Чтение метаданных из {CSV_PATH} (это может занять время)...")
    # Читаем CSV с разделителем ';'
    df = pd.read_csv(CSV_PATH, sep=';', on_bad_lines='skip')
    
    # Ищем колонку с KKS и путем (даже если кодировка кривая)
    kks_col = df.columns[0] # Первая колонка обычно KKS
    # Путь может быть в 5-й или 6-й колонке
    path_col = df.columns[5] if len(df.columns) > 5 else df.columns[-1]

    print(f"✅ Найдено {len(df)} строк. Начинаю импорт в очередь...")

    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    count = 0
    for _, row in df.iterrows():
        # В качестве ID пока будем использовать путь или KKS, 
        # так как ID Google Drive в CSV может не быть в явном виде.
        file_path = str(row[path_col])
        kks_name = str(row[kks_col])
        
        if file_path and file_path != 'nan':
            cursor.execute('''
            INSERT OR IGNORE INTO file_queue (gdrive_id, file_name, status)
            VALUES (?, ?, 'PENDING')
            ''', (file_path, kks_name))
            count += 1
            if count % 5000 == 0:
                print(f"📦 Импортировано {count} файлов...")

    conn.commit()
    conn.close()
    print(f"🏁 Готово! Очередь наполнена: {count} файлов ждут обработки.")

if __name__ == "__main__":
    populate_queue()
