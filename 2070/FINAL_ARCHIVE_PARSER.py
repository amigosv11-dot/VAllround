import os
import shutil
import time
import logging

# =========================================================================
# КОНФИГУРАЦИЯ (Измените пути, если они отличаются на целевом ПК)
# =========================================================================
LIST_FILE = r"C:\Users\Владимир\Desktop\VAllround_Labs\01.Парсинг\latest_versions.txt"
OLD_PREFIX = r"\\192.168.144.15\Archive"
SOURCE_PREFIX = r"H:\Мой диск\Archive РД"  # Исправлено на H:\Мой диск\Архив РД
DEST_PREFIX = r"D:\Base"

# Настройка логирования
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    handlers=[
        logging.FileHandler("gdrive_download.log", encoding='utf-8'),
        logging.StreamHandler()
    ]
)

class ArchiveParserDownloader:
    """Парсер списка файлов и загрузчик для работы в условиях плохого интернета."""
    
    def __init__(self, list_file, old_prefix, source_prefix, dest_prefix):
        self.list_file = list_file
        self.old_prefix = old_prefix.lower()
        self.source_prefix = source_prefix
        self.dest_prefix = dest_prefix
        self.files_queue = []

    def parse_list(self):
        """Парсит файл latest_versions.txt и формирует очередь на скачивание."""
        logging.info(f"Парсинг файла: {self.list_file}")
        
        if not os.path.exists(self.list_file):
            logging.error(f"Файл списка не найден: {self.list_file}")
            return False

        lines = []
        # Проверка кодировок (обычно utf-8 или cp1251 для Windows)
        for enc in ['utf-8', 'cp1251', 'latin1']:
            try:
                with open(self.list_file, 'r', encoding=enc) as f:
                    lines = f.readlines()
                    logging.info(f"Файл успешно прочитан (кодировка: {enc})")
                    break
            except UnicodeDecodeError:
                continue
        
        if not lines:
            logging.error("Не удалось прочитать содержимое файла.")
            return False

        for line in lines:
            # Ищем строки, содержащие наш старый сетевой префикс
            if self.old_prefix in line.lower():
                # Путь в файле обычно располагается после последнего символа '|'
                parts = line.split('|')
                if len(parts) >= 3:
                    raw_path = parts[-1].strip()
                    if raw_path.lower().startswith(self.old_prefix):
                        # Извлекаем часть пути после префикса
                        rel_path = raw_path[len(self.old_prefix):].lstrip('\\')
                        
                        source_path = os.path.join(self.source_prefix, rel_path)
                        dest_path = os.path.join(self.dest_prefix, rel_path)
                        
                        self.files_queue.append((source_path, dest_path))

        logging.info(f"Парсинг завершен. Найдено файлов: {len(self.files_queue)}")
        return True

    def start_download(self):
        """Запускает процесс последовательного скачивания с ретраями."""
        if not self.files_queue:
            logging.warning("Очередь файлов пуста.")
            return

        total = len(self.files_queue)
        success = 0
        skipped = 0
        errors = 0

        logging.info(f"Начинаю скачивание {total} файлов...")

        for i, (src, dst) in enumerate(self.files_queue, 1):
            progress = (i / total) * 100
            # Вывод прогресса
            if i % 10 == 0 or i == total:
                logging.info(f"Прогресс: {progress:.2f}% ({i}/{total})")

            # Пропускаем, если файл уже скачан
            if os.path.exists(dst):
                skipped += 1
                continue

            # Создаем структуру папок
            os.makedirs(os.path.dirname(dst), exist_ok=True)

            # Алгоритм скачивания с повторными попытками (ретраи)
            attempt = 0
            max_attempts = 5
            downloaded = False
            
            while attempt < max_attempts and not downloaded:
                try:
                    # Копирование из H:\ (Google Drive) на D:\
                    shutil.copy2(src, dst)
                    success += 1
                    downloaded = True
                except Exception as e:
                    attempt += 1
                    logging.warning(f"Ошибка при скачивании {os.path.basename(src)} (Попытка {attempt}/{max_attempts}): {e}")
                    if attempt < max_attempts:
                        # Пауза между попытками (увеличивается при плохом интернете)
                        time.sleep(5 * attempt)
                    else:
                        logging.error(f"Не удалось скачать файл после {max_attempts} попыток: {src}")
                        errors += 1

        logging.info("=" * 40)
        logging.info("ИТОГ РАБОТЫ:")
        logging.info(f"Всего в списке:  {total}")
        logging.info(f"Успешно скачано: {success}")
        logging.info(f"Уже были на ПК:  {skipped}")
        logging.info(f"Ошибок:          {errors}")
        logging.info("=" * 40)

if __name__ == "__main__":
    # Инициализация парсера
    downloader = ArchiveParserDownloader(
        list_file=LIST_FILE,
        old_prefix=OLD_PREFIX,
        source_prefix=SOURCE_PREFIX,
        dest_prefix=DEST_PREFIX
    )
    
    # Сначала парсим, потом качаем
    if downloader.parse_list():
        downloader.start_download()
