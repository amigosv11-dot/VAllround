import os
import csv
import re
import time
import logging
import io
from pypdf import PdfReader

# Библиотеки Google API (установите через install_api_deps.bat)
try:
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaIoBaseDownload
    from google_auth_oauthlib.flow import InstalledAppFlow
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    HAS_API = True
except ImportError:
    HAS_API = False

# =========================================================================
# КОНФИГУРАЦИЯ
# =========================================================================
LIST_FILE = r"C:\Users\Владимир\Desktop\VAllround_Labs\01.Парсинг\latest_versions.txt"
OUTPUT_CSV = r"C:\Users\Владимир\Desktop\VAllround_Labs\01.Парсинг\archive_metadata_cloud.csv"

# Если диск подключен:
GDRIVE_LOCAL_PATH = r"H:\Мой диск\Архив РД"

# Если работаем через API (ID папки из вашей ссылки):
GDRIVE_ROOT_FOLDER_ID = "1H8EIy01KkVcF23pmgFolfPyhJEcVlolT"
SCOPES = ['https://www.googleapis.com/auth/drive.readonly']

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(message)s')

class CloudArchiveParser:
    def __init__(self):
        self.service = None
        self.folder_cache = {} # Путь -> ID папки в Google Drive
        
    def authenticate_google_drive(self):
        """Авторизация в Google Drive API."""
        if not HAS_API:
            logging.error("Библиотеки Google API не установлены!")
            return False
            
        creds = None
        if os.path.exists('token.json'):
            creds = Credentials.from_authorized_user_file('token.json', SCOPES)
            
        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            else:
                if not os.path.exists('credentials.json'):
                    logging.warning("Файл 'credentials.json' не найден. Работа через API невозможна.")
                    return False
                flow = InstalledAppFlow.from_client_secrets_file('credentials.json', SCOPES)
                creds = flow.run_local_server(port=0)
            with open('token.json', 'w') as token:
                token.write(creds.to_json())
        
        self.service = build('drive', 'v3', credentials=creds)
        logging.info("Успешно авторизовано в Google Drive API.")
        return True

    def get_file_metadata_api(self, relative_path):
        """Ищет файл в GDrive через API и возвращает (стр, размер_мб)."""
        if not self.service:
            return "Нет API", 0.0

        try:
            # Разбиваем путь на части для поиска папка за папкой (кэшируем ID)
            parts = relative_path.replace('\\', '/').split('/')
            filename = parts[-1]
            parent_id = GDRIVE_ROOT_FOLDER_ID

            # Рекурсивный поиск папок (чтобы не спамить запросами)
            for i in range(len(parts) - 1):
                folder_name = parts[i]
                path_so_far = "/".join(parts[:i+1])
                
                if path_so_far in self.folder_cache:
                    parent_id = self.folder_cache[path_so_far]
                else:
                    query = f"name='{folder_name}' and '{parent_id}' in parents and mimeType='application/vnd.google-apps.folder' and trashed=false"
                    results = self.service.files().list(q=query, fields="files(id)").execute()
                    files = results.get('files', [])
                    if not files:
                        return "Папка не найдена", 0.0
                    parent_id = files[0]['id']
                    self.folder_cache[path_so_far] = parent_id

            # Ищем сам файл
            query = f"name='{filename}' and '{parent_id}' in parents and trashed=false"
            results = self.service.files().list(q=query, fields="files(id, size)").execute()
            files = results.get('files', [])
            
            if not files:
                return "Файл не найден", 0.0
            
            file_id = files[0]['id']
            size_mb = round(int(files[0].get('size', 0)) / (1024 * 1024), 2)

            # Чтобы узнать количество страниц БЕЗ скачивания всего файла, 
            # скачаем только первые 32КБ и последние 32КБ (обычно хватает для метаданных PDF)
            # РАБОТАЕТ МЕДЛЕННО НА ПЛОХОМ ИНТЕРНЕТЕ
            request = self.service.files().get_media(fileId=file_id)
            fh = io.BytesIO()
            downloader = MediaIoBaseDownload(fh, request)
            # Мы все же скачаем минимальную часть (или весь, если PDF маленький)
            done = False
            while not done:
                status, done = downloader.next_chunk()
                if status: break # Нам нужны только первые блоки для pypdf часто

            fh.seek(0)
            reader = PdfReader(fh)
            pages = len(reader.pages)
            return pages, size_mb

        except Exception as e:
            return f"Ошибка API: {str(e)}", 0.0

    def get_file_metadata_local(self, full_path):
        """Метод для работы через подключенный диск H:"""
        if not os.path.exists(full_path):
            return "Не найден на H:", 0.0
        try:
            size_mb = round(os.path.getsize(full_path) / (1024 * 1024), 2)
            with open(full_path, "rb") as f:
                pages = len(PdfReader(f).pages)
            return pages, size_mb
        except Exception as e:
            return "Ошибка чтения", 0.0

def main():
    parser = CloudArchiveParser()
    use_api = parser.authenticate_google_drive()
    
    if not use_api:
        logging.info("API не настроено. Буду пробовать через локальный диск H: (если он есть).")

    group_re = re.compile(r"=== (RPR\.[^ ]+) ===")
    file_re = re.compile(r"\[([^\]]+)\]\s+([^|]+)\|\s+([^|]+)\|\s+(\\\\192\.168\.144\.15\\Archive\\[^ ]+)")

    with open(LIST_FILE, 'r', encoding='utf-8', errors='ignore') as f_in, \
         open(OUTPUT_CSV, 'w', encoding='utf-8-sig', newline='') as f_out:
        
        writer = csv.writer(f_out, delimiter=';')
        writer.writerow(['KKS Группа', 'Тип', 'Лист/Имя', 'Дата', 'Путь Сеть', 'Листов', 'Размер МБ'])
        
        current_group = ""
        count = 0
        
        for line in f_in:
            g_match = group_re.search(line)
            if g_match:
                current_group = g_match.group(1)
                continue
                
            f_match = file_re.search(line)
            if f_match:
                f_type, f_name, f_date, net_path = f_match.groups()
                rel_path = net_path.replace(r"\\192.168.144.15\Archive", "").strip("\\")
                
                # Выбор метода
                if use_api:
                    pages, size = parser.get_file_metadata_api(rel_path)
                else:
                    local_full = os.path.join(GDRIVE_LOCAL_PATH, rel_path)
                    pages, size = parser.get_file_metadata_local(local_full)
                
                writer.writerow([current_group, f_type.strip(), f_name.strip(), f_date.strip(), net_path, pages, size])
                
                count += 1
                if count % 10 == 0:
                    logging.info(f"Обработано файлов: {count}")

if __name__ == "__main__":
    main()
