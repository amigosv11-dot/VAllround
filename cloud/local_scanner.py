import os
import fitz  # PyMuPDF
import hashlib
from firestore_queue import TaskQueue

def get_file_hash(filepath: str) -> str:
    """Генерирует MD5 хеш файла для защиты от дубликатов."""
    hasher = hashlib.md5()
    with open(filepath, 'rb') as f:
        buf = f.read(65536)
        while len(buf) > 0:
            hasher.update(buf)
            buf = f.read(65536)
    return hasher.hexdigest()

def is_text_pdf(filepath: str) -> bool:
    """
    Проверяет, является ли PDF текстовым (векторным) или просто сканом (картинкой).
    Использует простую эвристику: если на первой странице достаточно текста, считаем текстовым.
    """
    try:
        doc = fitz.open(filepath)
        if len(doc) == 0:
            return False
            
        # Проверяем первую страницу на наличие текста
        page = doc[0]
        text_length = len(page.get_text())
        doc.close()
        
        # Если текста больше 10 символов, считаем, что это не скан (для чертежей бывает мало текста на первой странице)
        return text_length > 10
    except Exception as e:
        print(f"Ошибка при анализе {filepath}: {e}")
        return False

def scan_directory(directory: str, test_mode: bool = False):
    """
    Рекурсивно сканирует директорию на наличие PDF-файлов и добавляет сканы в очередь Firestore.
    """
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
                    # Для отладки можем получать длину из fitz, но пока просто пишем статус:
                    print("  -> Текстовый PDF. Пропускаем OCR.")
                    text_pdfs_found += 1
                    # TODO: В будущем здесь можно добавить прямой парсинг текста
                else:
                    print("  -> Скан обнаружен. Добавляем в очередь OCR.")
                    scans_found += 1
                    file_hash = get_file_hash(filepath)
                    
                    if not test_mode:
                        # Добавляем задачу в Firestore
                        doc_ref = queue.db.collection(queue.collection_name).document(file_hash)
                        doc_snap = doc_ref.get()
                        
                        if doc_snap.exists:
                            print("  -> ОШИБКА/ПРЕДУПРЕЖДЕНИЕ: Файл уже есть в базе (по хешу). Пропуск.")
                        else:
                            doc_ref.set({
                                "filepath": filepath,
                                "filename": file,
                                "ocr_pending": 1,
                                "status": "pending",
                                "needs_vision": 0, # 0 = Flash справится, 1 = нужен Sonnet
                                "added_at": firestore.SERVER_TIMESTAMP
                            })
                            print("  -> Успешно добавлено в Firestore.")
    
    print("\n--- Отчет о сканировании ---")
    print(f"Всего PDF обработано : {files_processed}")
    print(f"Текстовых PDF        : {text_pdfs_found}")
    print(f"Сканов (в очередь)   : {scans_found}")

if __name__ == "__main__":
    import argparse
    from google.cloud import firestore  # Импортируем здесь, чтобы не падало в test_mode если не нужно
    
    parser = argparse.ArgumentParser(description="Локальный сканер архива PDF")
    parser.add_argument("--dir", type=str, required=True, help="Путь к директории для сканирования")
    parser.add_argument("--test", action="store_true", help="Запуск в тестовом режиме (без записи в Firestore)")
    
    args = parser.parse_args()
    
    if not os.path.exists(args.dir):
         print(f"Ошибка: Директория {args.dir} не найдена.")
    else:
         scan_directory(args.dir, test_mode=args.test)
