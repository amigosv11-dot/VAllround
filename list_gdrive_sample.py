
import os
import pickle
from googleapiclient.discovery import build
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request

# ID папки, который ты дал
FOLDER_ID = '1H8EIy01KkVcF23pmgFolfPyhJEcVlolT'
CREDENTIALS_PATH = r'C:\Users\Владимир\Desktop\VAllround_Labs\01.Парсинг\credentials.json'

def get_drive_service():
    creds = None
    # Мы не можем запустить браузер, поэтому ищем существующий токен
    token_path = r'C:\Users\Владимир\Desktop\VAllround_Labs\01.Парсинг\token.pickle'
    if os.path.exists(token_path):
        with open(token_path, 'rb') as token:
            creds = pickle.load(token)
    
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            print("Ошибка: Требуется первичная авторизация через браузер. Токен не найден.")
            return None
    
    return build('drive', 'v3', credentials=creds)

def list_sample_files():
    service = get_drive_service()
    if not service:
        return

    query = f"'{FOLDER_ID}' in parents and mimeType='application/pdf' and trashed=false"
    results = service.files().list(q=query, pageSize=5, fields="nextPageToken, files(id, name)").execute()
    items = results.get('files', [])

    if not items:
        print('Файлы не найдены.')
    else:
        print('Найдены PDF файлы в облаке:')
        for item in items:
            print(f"{item['name']} (ID: {item['id']})")

if __name__ == '__main__':
    list_sample_files()
