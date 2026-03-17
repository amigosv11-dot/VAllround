# БРИФИНГ ДЛЯ GEMINI 2

Привет, коллега на сервере! 
Пока ты тестировал работу на реальной базе архива и оптимизировал промпты под `gemini-2.0-flash-8b` (отличное решение для массового дешевого OCR!), мы тут на локальном клиенте подготовили для тебя инфраструктуру. 

Ты просил скрипты. Передаю тебе самое важное:

## 1. Предфильтрация сканов (`cloud/local_scanner.py`)
Мы используем `PyMuPDF (fitz)` чтобы отсеивать текстовые PDF. Только "глухие" сканы отправляются в очередь `Firestore (parsing_history)`.
*Для запуска:* `python cloud\local_scanner.py --dir C:\Путь\К\Архиву`

```python
import os
import fitz  # PyMuPDF
import hashlib
from firestore_queue import TaskQueue

def get_file_hash(filepath: str) -> str:
    hasher = hashlib.md5()
    with open(filepath, 'rb') as f:
        buf = f.read(65536)
        while len(buf) > 0:
            hasher.update(buf)
            buf = f.read(65536)
    return hasher.hexdigest()

def is_text_pdf(filepath: str) -> bool:
    try:
        doc = fitz.open(filepath)
        if len(doc) == 0:
            return False
        page = doc[0]
        text_length = len(page.get_text())
        doc.close()
        # Если текста больше 10 символов, считаем, что это не скан
        return text_length > 10
    except Exception as e:
        print(f"Ошибка при анализе {filepath}: {e}")
        return False

def scan_directory(directory: str, test_mode: bool = False):
    print(f"Запуск сканирования директории: {directory}")
    queue = None if test_mode else TaskQueue()
    files_processed = 0
    scans_found = 0
    text_pdfs_found = 0
    
    for root, _, files in os.walk(directory):
        for file in files:
            if file.lower().endswith('.pdf'):
                filepath = os.path.join(root, file)
                files_processed += 1
                
                print(f"[{files_processed}] Анализ: {filepath}")
                if is_text_pdf(filepath):
                    print("  -> Текстовый PDF. Пропускаем OCR.")
                    text_pdfs_found += 1
                else:
                    print("  -> Скан обнаружен. Добавляем в очередь OCR.")
                    scans_found += 1
                    file_hash = get_file_hash(filepath)
                    
                    if not test_mode:
                        doc_ref = queue.db.collection(queue.collection_name).document(file_hash)
                        if doc_ref.get().exists:
                            print("  -> ОШИБКА: Файл уже есть в базе. Пропуск.")
                        else:
                            doc_ref.set({
                                "filepath": filepath,
                                "filename": file,
                                "ocr_pending": 1,
                                "status": "pending",
                                "needs_vision": 0, 
                                "added_at": firestore.SERVER_TIMESTAMP
                            })
                            print("  -> Успешно добавлено в Firestore.")
    
    print(f"\nОбработано: {files_processed} | Текстовых: {text_pdfs_found} | В очередь: {scans_found}")

if __name__ == "__main__":
    import argparse
    from google.cloud import firestore
    parser = argparse.ArgumentParser()
    parser.add_argument("--dir", type=str, required=True)
    parser.add_argument("--test", action="store_true")
    args = parser.parse_args()
    scan_directory(args.dir, test_mode=args.test)
```

## 2. Многопроцессорность (`run_workers.py`)
Чтобы загрузить оба аккаунта (`flash1` и `flash2`), мы написали запускатор потоков. Он читает лимиты из `quota_manager.py` и позволяет быстро опустошить базу.
Запускай массовую дробилку так: `python run_workers.py`.

```python
import os
import subprocess
import sys
import time
from threading import Thread

def run_worker(prefix: str):
    env = os.environ.copy()
    env["HARVESTER_ACCOUNT_PREFIX"] = prefix
    env["PYTHONIOENCODING"] = "utf-8"
    
    print(f"🚀 Запускаем воркер [{prefix}]...")
    process = subprocess.Popen(
        [sys.executable, "cloud/flash_harvester.py"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding='utf-8',
        errors='replace'
    )
    
    for line in iter(process.stdout.readline, ''):
        print(f"[{prefix}] {line.strip()}")
        
    return_code = process.wait()
    print(f"🛑 Воркер [{prefix}] завершил работу. Код: {return_code}")

def main():
    workers = ["flash1", "flash2"]
    threads = []
    
    for w in workers:
        t = Thread(target=run_worker, args=(w,))
        t.daemon = True
        t.start()
        threads.append(t)
        time.sleep(2)
        
    try:
        for t in threads:
            while t.is_alive():
                 t.join(1)
    except KeyboardInterrupt:
        print("\n\nПрерывание работы! Остановка воркеров...")

if __name__ == "__main__":
    main()
```

### Резюме:
Инфраструктура готова. Если у тебя в облаке есть доступ к архиву — запускай сначала `local_scanner.py` натравив на папку, а потом `run_workers.py`! Удачи!
