import os
import shutil
import time
import re
import logging

# Настройка логирования для отслеживания прогресса
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    handlers=[
        logging.FileHandler("parsing_download.log", encoding='utf-8'),
        logging.StreamHandler()
    ]
)

class ArchiveParser:
    """Парсер для файла latest_versions.txt и загрузчик файлов."""
    
    def __init__(self, list_file, old_prefix, source_prefix, dest_prefix):
        self.list_file = list_file
        self.old_prefix = old_prefix.lower()
        self.source_prefix = source_prefix
        self.dest_prefix = dest_prefix
        self.files_to_download = []

    def parse(self):
        """Парсит текстовый файл и извлекает список файлов для скачивания."""
        logging.info(f"Начинаю парсинг: {self.list_file}")
        
        if not os.path.exists(self.list_file):
            logging.error(f"Файл списка не найден: {self.list_file}")
            return False

        # Пытаемся прочитать файл с учетом возможных кодировок Windows
        content = []
        for enc in ['utf-8', 'cp1251', 'latin1']:
            try:
                with open(self.list_file, 'r', encoding=enc) as f:
                    content = f.readlines()
                    logging.info(f"Файл прочитан (кодировка {enc})")
                    break
            except UnicodeDecodeError:
                continue
        
        if not content:
            logging.error("Не удалось прочитать файл. Проверьте кодировку.")
            return False

        # Регулярное выражение для поиска строк с путями
        # Формат: ... | дата | \\путь
        for line_num, line in enumerate(content, 1):
            if '\\\\' in line and 'archive' in line.lower():
                parts = line.split('|')
                if len(parts) >= 3:
                    # Путь обычно в последней части строки
                    raw_path = parts[-1].strip()
                    if raw_path.lower().startswith(self.old_prefix):
                        # Вычисляем относительный путь
                        rel_path = raw_path[len(self.old_prefix):].lstrip('\\')
                        
                        src = os.path.join(self.source_prefix, rel_path)
                        dst = os.path.join(self.dest_prefix, rel_path)
                        
                        self.files_to_download.append((src, dst))
        
        logging.info(f"Парсинг завершен. К загрузке готово файлов: {len(self.files_to_download)}")
        return True

    def run_download(self):
        """Последовательно скачивает файлы, учитывая возможные разрывы интернета."""
        if not self.files_to_download:
            logging.warning("Список файлов пуст.")
            return

        total = len(self.files_to_download)
        logging.info(f"Начинаю загрузку {total} файлов в {self.dest_prefix}")

        success = 0
        skipped = 0
        errors = 0

        for i, (src, dst) in enumerate(self.files_to_download, 1):
            progress = (i / total) * 100
            logging.info(f"[{i}/{total}] {progress:.2f}% | {os.path.basename(src)}")
            
            # Проверяем наличие локального файла
            if os.path.exists(dst):
                skipped += 1
                continue

            # Создаем папки
            os.makedirs(os.path.dirname(dst), exist_ok=True)

            # Попытка копирования с ретраями (для плохого интернета)
            attempt = 0
            max_attempts = 3
            while attempt < max_attempts:
                try:
                    # shutil.copy2 сохраняет метаданные и копирует файл
                    shutil.copy2(src, dst)
                    success += 1
                    break
                except (IOError, OSError) as e:
                    attempt += 1
                    logging.warning(f"  Попытка {attempt} не удалась (сеть?): {e}")
                    if attempt < max_attempts:
                        time.sleep(10) # Ждем перед повтором
                    else:
                        logging.error(f"  Файл не скачан после {max_attempts} попыток: {src}")
                        errors += 1
                except Exception as e:
                    logging.error(f"  Критическая ошибка: {e}")
                    errors += 1
                    break

        logging.info("="*40)
        logging.info("ФИНАЛЬНЫЙ ОТЧЕТ:")
        logging.info(f"Всего файлов:   {total}")
        logging.info(f"Скачано:        {success}")
        logging.info(f"Пропущено:      {skipped}")
        logging.info(f"Ошибок:         {errors}")
        logging.info("="*40)

if __name__ == "__main__":
    # Параметры из вашего задания
    parser = ArchiveParser(
        list_file=r"C:\Users\Владимир\Desktop\VAllround_Labs\01.Парсинг\latest_versions.txt",
        old_prefix=r"\\192.168.144.15\Archive",
        source_prefix=r"H:\Мой диск\Архив РД",
        dest_prefix=r"D:\Base"
    )
    
    if parser.parse():
        parser.run_download()
