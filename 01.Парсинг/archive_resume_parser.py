import os
import csv
import re
import time
import logging
import io
from pypdf import PdfReader

# Библиотеки Google API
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
# Целевой файл (теперь один основной, с поддержкой дозаписи)
OUTPUT_CSV = r"C:\Users\Владимир\Desktop\VAllround_Labs\01.Парсинг\archive_metadata_full.csv"

# Если диск H: подключен (как резервный вариант)
GDRIVE_LOCAL_PATH = r"H:\Мой диск\Архив РД"
SOURCE_NET_PREFIX = r"\\192.168.144.15\Archive"

GDRIVE_ROOT_FOLDER_ID = "1H8EIy01KkVcF23pmgFolfPyhJEcVlolT"
SCOPES = ['https://www.googleapis.com/auth/drive.readonly']

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(message)s')

class SmartArchiveEnricher:
    def __init__(self):
        self.service = None
        self.folder_cache = {}
        self.already_processed = set()
        self.load_existing_results()

    def load_existing_results(self):
        """Загружает уже обработанные пути из CSV, чтобы не повторяться."""
        if os.path.exists(OUTPUT_CSV):
            logging.info(f"Загрузка существующих результатов из {OUTPUT_CSV}...")
            try:
                with open(OUTPUT_CSV, 'r', encoding='utf-8-sig') as f:
                    reader = csv.DictReader(f, delimiter=';')
                    for row in reader:
                        # Ориентируемся по сетевому пути как уникальному ключу
                        net_path = row.get('Путь Сеть') or row.get('Сетевой путь')
                        if net_path:
                            self.already_processed.add(net_path.strip())
                logging.info(f"Найдено уже обработанных файлов: {len(self.already_processed)}")
            except Exception as e:
                logging.warning(f"Не удалось прочитать существующий CSV (возможно, пустой): {e}")

    def authenticate(self):
        """Авторизация."""
        if not HAS_API: return False
        creds = None
        if os.path.exists('token.json'):
            creds = Credentials.from_authorized_user_file('token.json', SCOPES)
        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            else:
                if not os.path.exists('credentials.json'): return False
                flow = InstalledAppFlow.from_client_secrets_file('credentials.json', SCOPES)
                creds = flow.run_local_server(port=0)
            with open('token.json', 'w') as token:
                token.write(creds.to_json())
        self.service = build('drive', 'v3', credentials=creds)
        return True

    def get_meta_api(self, rel_path):
        """Metadata via API."""
        try:
            parts = rel_path.replace('\\', '/').split('/')
            filename = parts[-1]
            parent_id = GDRIVE_ROOT_FOLDER_ID

            for i in range(len(parts) - 1):
                folder_name = parts[i]
                path_key = "/".join(parts[:i+1])
                if path_key in self.folder_cache:
                    parent_id = self.folder_cache[path_key]
                else:
                    q = f"name='{folder_name}' and '{parent_id}' in parents and mimeType='application/vnd.google-apps.folder' and trashed=false"
                    res = self.service.files().list(q=q, fields="files(id)").execute().get('files', [])
                    if not res: return "Папка не найдена", 0.0
                    parent_id = res[0]['id']
                    self.folder_cache[path_key] = parent_id

            q = f"name='{filename}' and '{parent_id}' in parents and trashed=false"
            res = self.service.files().list(q=q, fields="files(id, size)").execute().get('files', [])
            if not res: return "Не найден", 0.0
            
            f_id, size = res[0]['id'], round(int(res[0].get('size', 0))/(1024*1024), 2)
            
            # Скачиваем только начало для PDF (оптимизация pypdf)
            req = self.service.files().get_media(fileId=f_id)
            fh = io.BytesIO()
            downloader = MediaIoBaseDownload(fh, req, chunksize=128*1024)
            downloader.next_chunk() # грузим первый чанк
            fh.seek(0)
            try:
                pages = len(PdfReader(fh).pages)
            except:
                # Если первый чанк не помог, pypdf может ругнуться, но размер мы уже знаем
                pages = "PDF Metadata Error"
            return pages, size
        except Exception as e:
            return f"Error: {str(e)[:20]}", 0.0

    def get_meta_local(self, full_path):
        """Metadata via Local Drive H:"""
        if not os.path.exists(full_path): return "Нет на H:", 0.0
        try:
            size = round(os.path.getsize(full_path)/(1024*1024), 2)
            with open(full_path, "rb") as f:
                pages = len(PdfReader(f).pages)
            return pages, size
        except: return "Read Error", 0.0

def main():
    enricher = SmartArchiveEnricher()
    use_api = enricher.authenticate()
    
    if use_api: logging.info("Работа через Google Drive API")
    else: logging.info("API не доступно, переключение на диск H:")

    fieldnames = ['KKS Группа', 'Тип', 'Лист/Имя', 'Дата', 'Путь Сеть', 'Листов', 'Размер МБ']
    file_exists = os.path.exists(OUTPUT_CSV)

    group_re = re.compile(r"=== (RPR\.[^ ]+) ===")
    file_re = re.compile(r"\[([^\]]+)\]\s+([^|]+)\|\s+([^|]+)\|\s+(\\\\192\.168\.144\.15\\Archive\\[^ ]+)")

    with open(LIST_FILE, 'r', encoding='utf-8', errors='ignore') as f_in, \
         open(OUTPUT_CSV, 'a', encoding='utf-8-sig', newline='') as f_out: # 'a' для дозаписи
        
        writer = csv.DictWriter(f_out, fieldnames=fieldnames, delimiter=';')
        if not file_exists:
            writer.writeheader()

        count = 0
        added = 0
        
        for line in f_in:
            g_match = group_re.search(line)
            if g_match:
                current_group = g_match.group(1)
                continue
                
            f_match = file_re.search(line)
            if f_match:
                f_type, f_name, f_date, net_path = f_match.groups()
                net_path = net_path.strip()
                
                # ПРОПУСК, если уже в файле
                if net_path in enricher.already_processed:
                    continue

                rel_path = net_path.replace(SOURCE_NET_PREFIX, "").strip("\\")
                
                if use_api:
                    pages, size = enricher.get_meta_api(rel_path)
                else:
                    pages, size = enricher.get_meta_local(os.path.join(GDRIVE_LOCAL_PATH, rel_path))
                
                writer.writerow({
                    'KKS Группа': current_group,
                    'Тип': f_type.strip(),
                    'Лист/Имя': f_name.strip(),
                    'Дата': f_date.strip(),
                    'Путь Сеть': net_path,
                    'Листов': pages,
                    'Размер МБ': size
                })
                
                added += 1
                if added % 10 == 0:
                    logging.info(f"Добавлено новых записей: {added}...")
                    f_out.flush() # Сохраняем на диск чаще на случай сбоя

    logging.info(f"Завершено. Добавлено {added} новых файлов в {OUTPUT_CSV}")

if __name__ == "__main__":
    main()
