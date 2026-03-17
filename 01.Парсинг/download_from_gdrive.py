import os
import shutil
import time

# Конфигурация путей
LIST_FILE = r"C:\Users\Владимир\Desktop\VAllround_Labs\01.Парсинг\latest_versions.txt"
OLD_PREFIX = r"\\192.168.144.15\Archive"
SOURCE_PREFIX = r"H:\Мой диск\Архив РД"
DEST_PREFIX = r"D:\Base"

def download_files():
    if not os.path.exists(LIST_FILE):
        print(f"Ошибка: Файл списка не найден: {LIST_FILE}")
        return

    print(f"Читаем список из: {LIST_FILE}")
    
    files_to_copy = []
    # Попробуем прочитать файл. Если utf-8 не сработает, попробуем cp1251 (стандарт для Windows в РФ)
    encodings = ['utf-8', 'cp1251', 'latin1']
    content = None
    
    for enc in encodings:
        try:
            with open(LIST_FILE, 'r', encoding=enc) as f:
                lines = f.readlines()
                print(f"Успешно прочитано (кодировка {enc})")
                content = lines
                break
        except UnicodeDecodeError:
            continue

    if not content:
        print("Ошибка: Не удалось прочитать файл ни в одной из кодировок (utf-8, cp1251)")
        return

    for line in content:
        if OLD_PREFIX in line:
            # Находим начало пути
            start_index = line.find(OLD_PREFIX)
            if start_index != -1:
                remote_path = line[start_index:].strip()
                # Удаляем возможные артефакты в конце
                if remote_path.endswith(']'): # На всякий случай
                    remote_path = remote_path.split(']')[0].strip()
                
                # Относительный путь (убираем префикс)
                rel_path = remote_path[len(OLD_PREFIX):].lstrip('\\')
                
                source_path = os.path.join(SOURCE_PREFIX, rel_path)
                dest_path = os.path.join(DEST_PREFIX, rel_path)
                files_to_copy.append((source_path, dest_path))

    total_files = len(files_to_copy)
    print(f"Найдено файлов для копирования: {total_files}")
    
    if total_files == 0:
        # Для отладки выведем первые 10 строк
        print("Пример первых 10 строк файла:")
        for l in content[:10]:
            print(f"DEBUG: {repr(l)}")
        return

    # Начинаем копирование
    copied_count = 0
    skipped_count = 0
    error_count = 0

    start_time = time.time()

    # Спросим пользователя перед началом или просто пойдем (раз агент - то идем)
    # Но для безопасности ограничимся выводом первых 5 файлов
    print(f"Пример первого переноса:\n  ИЗ: {files_to_copy[0][0]}\n  В:  {files_to_copy[0][1]}")

    for i, (src, dst) in enumerate(files_to_copy):
        # Progress reporting every 10 files or 1%
        if i % 10 == 0 or i == total_files - 1:
            progress = (i + 1) / total_files * 100
            print(f"[{i+1}/{total_files}] {progress:.2f}% | Текущий: {os.path.basename(src)}")
        
        if os.path.exists(dst):
            skipped_count += 1
            continue

        os.makedirs(os.path.dirname(dst), exist_ok=True)

        try:
            shutil.copy2(src, dst)
            copied_count += 1
        except FileNotFoundError:
            # print(f"  Файл не найден: {src}")
            error_count += 1
        except Exception as e:
            print(f"  Ошибка на {src}: {e}")
            error_count += 1
            time.sleep(1)

    end_time = time.time()
    duration = end_time - start_time

    print("\n" + "="*50)
    print("ЗАВЕРШЕНО")
    print(f"Всего документов:     {total_files}")
    print(f"Скачано (скопировано): {copied_count}")
    print(f"Пропущено:            {skipped_count}")
    print(f"Не найдено в облаке:  {error_count}")
    print(f"Время:                {duration:.2f} сек")
    print("="*50)

if __name__ == "__main__":
    download_files()
