import os
import io
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload
from dotenv import load_dotenv

# Загружаем переменные окружения (если нужны, но тут в основном работа с токеном)
load_dotenv()

# === НАСТРОЙКИ ===
# ВСТАВЬ СЮДА ID ТОЙ ЖЕ ПАПКИ, ЧТО И В UPLOADER
DRIVE_FOLDER_ID = "ВСТАВЬ_СЮДА_ID_ПАПКИ_С_ГУГЛ_ДИСКА"

# Куда сохранять память локально
LOCAL_MEMORY_DIR = r"c:\Users\Владимир\Desktop\VAllround_Labs\документы\память"

# Scopes (Read only достаточно для скачивания)
SCOPES = ['https://www.googleapis.com/auth/drive.readonly']

def get_service():
    creds = None
    if os.path.exists('token.json'):
        creds = Credentials.from_authorized_user_file('token.json', SCOPES)
    
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(
                'credentials.json', SCOPES)
            creds = flow.run_local_server(port=0)
        
        with open('token.json', 'w') as token:
            token.write(creds.to_json())

    return build('drive', 'v3', credentials=creds)

def download_file(service, file_id, file_name):
    request = service.files().get_media(fileId=file_id)
    file_path = os.path.join(LOCAL_MEMORY_DIR, file_name)
    
    # Создаем папку, если нет
    os.makedirs(os.path.dirname(file_path), exist_ok=True)

    print(f"⬇️ Скачиваю: {file_name} ...")
    fh = io.FileIO(file_path, 'wb')
    downloader = MediaIoBaseDownload(fh, request)
    done = False
    while done is False:
        status, done = downloader.next_chunk()
        # print(f"Download {int(status.progress() * 100)}%.")
    print(f"✅ Сохранено: {file_path}")

def main():
    # Проверка наличия credentials
    if not os.path.exists('credentials.json'):
        print("❌ ОШИБКА: Нет файла credentials.json!")
        return

    print("🔐 Авторизация...")
    try:
        service = get_service()
    except Exception as e:
        print(f"Ошибка авторизации (удали token.json и попробуй снова): {e}")
        return

    print(f"📂 Сканирую папку облака: {DRIVE_FOLDER_ID}...")
    
    # Получаем список файлов в папке (Markdown и JSON)
    results = service.files().list(
        q=f"'{DRIVE_FOLDER_ID}' in parents and trashed=false",
        fields="nextPageToken, files(id, name, mimeType)"
    ).execute()
    
    items = results.get('files', [])

    if not items:
        print("📭 Папка в облаке пуста.")
    else:
        print(f"Найдено {len(items)} файлов. Начинаю синхронизацию...")
        for item in items:
            # Скачиваем только память и логи
            if item['name'].endswith(('.md', '.json', '.txt', '.log')):
                download_file(service, item['id'], item['name'])

if __name__ == '__main__':
    main()