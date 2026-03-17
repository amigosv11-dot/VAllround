import os
import csv
import re
import logging
from pypdf import PdfReader

# =========================================================================
# КОНФИГУРАЦИЯ
# =========================================================================
LIST_FILE = r"C:\Users\Владимир\Desktop\VAllround_Labs\01.Парсинг\latest_versions.txt"
# Скрипт будет искать файлы здесь (согласно вашему пути для Google Cloud)
GDRIVE_ROOT = r"G:\Мой диск\Архив РД" 
SOURCE_NET_PREFIX = r"\\192.168.144.15\Archive"
OUTPUT_CSV = r"C:\Users\Владимир\Desktop\VAllround_Labs\01.Парсинг\archive_metadata_full.csv"

# Настройка логирования для отслеживания прогресса в консоли
logging.basicConfig(
    level=logging.INFO, 
    format='%(asctime)s - %(message)s',
    handlers=[logging.StreamHandler()]
)

def get_pdf_metadata(filepath):
    """Возвращает (количество_страниц, размер_мб)."""
    if not os.path.exists(filepath):
        return "Файл не найден", 0.0
    
    try:
        # Размер файла в МБ
        size_mb = round(os.path.getsize(filepath) / (1024 * 1024), 2)
        
        # Чтение количества страниц (требует скачивания метаданных из облака)
        with open(filepath, "rb") as f:
            reader = PdfReader(f)
            pages = len(reader.pages)
        return pages, size_mb
    except Exception as e:
        return f"Ошибка чтения: {str(e)}", 0.0

def main():
    logging.info("--- ЗАПУСК ПАРСЕРА МЕТАДАННЫХ ---")
    
    if not os.path.exists(LIST_FILE):
        logging.error(f"Исходный файл не найден: {LIST_FILE}")
        return

    # Регулярные выражения для разбора структуры файла
    group_pattern = re.compile(r"=== (RPR\.[^ ]+) ===")
    file_pattern = re.compile(r"\[([^\]]+)\]\s+([^|]+)\|\s+([^|]+)\|\s+(\\\\192\.168\.144\.15\\Archive\\[^ ]+)")

    # Пробуем разные кодировки (Windows часто использует cp1251)
    lines = []
    for enc in ['utf-8', 'cp1251']:
        try:
            with open(LIST_FILE, 'r', encoding=enc) as f:
                lines = f.readlines()
                logging.info(f"Файл прочитан в кодировке {enc}")
                break
        except UnicodeDecodeError:
            continue

    if not lines:
        logging.error("Не удалось прочитать файл списка.")
        return

    current_group = "Не определена"
    processed_count = 0
    
    logging.info(f"Начинаю обработку {len(lines)} строк...")

    with open(OUTPUT_CSV, 'w', encoding='utf-8-sig', newline='') as csvfile:
        writer = csv.writer(csvfile, delimiter=';')
        # Заголовки: оригинальные данные + 2 новых столбца (Листы и Размер)
        writer.writerow([
            'Группа (KKS)', 'Тип', 'Наименование/Лист', 'Дата изменения', 
            'Сетевой путь', 'Локальный путь (Cloud)', 'Кол-во листов', 'Размер (МБ)'
        ])

        for line in lines:
            line = line.strip()
            if not line: continue

            # Проверяем, не заголовок ли это группы
            group_match = group_pattern.search(line)
            if group_match:
                current_group = group_match.group(1)
                continue

            # Проверяем строку с файлом
            file_match = file_pattern.search(line)
            if file_match:
                f_type = file_match.group(1).strip()
                f_label = file_match.group(2).strip()
                f_date = file_match.group(3).strip()
                f_net_path = file_match.group(4).strip()

                # Преобразование сетевого пути в путь Google Drive
                rel_path = f_net_path.replace(SOURCE_NET_PREFIX, "").lstrip("\\")
                cloud_path = os.path.join(GDRIVE_ROOT, rel_path)

                # Получаем метаданные (самая долгая часть)
                pages, size_mb = get_pdf_metadata(cloud_path)
                
                # Запись в CSV
                writer.writerow([
                    current_group, f_type, f_label, f_date, 
                    f_net_path, cloud_path, pages, size_mb
                ])
                
                processed_count += 1
                if processed_count % 50 == 0:
                    logging.info(f"Обработано файлов: {processed_count}...")

    logging.info(f"--- ЗАВЕРШЕНО ---")
    logging.info(f"Итого обработано файлов: {processed_count}")
    logging.info(f"Результат сохранен в: {OUTPUT_CSV}")

if __name__ == "__main__":
    main()
