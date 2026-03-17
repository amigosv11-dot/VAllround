import json
from googleapiclient.discovery import build

# Предполагается, что авторизация (creds) уже настроена
# service = build('drive', 'v3', credentials=creds)

# Укажите ID папки, где лежат ваши чертежи и документы
folder_id = 'https://drive.google.com/drive/folders/1H8EIy01KkVcF23pmgFolfPyhJEcVlolT?usp=drive_link'

# Запрос: искать только PDF, только в этой папке, исключая корзину
query = f"'{folder_id}' in parents and mimeType='application/pdf' and trashed=false"

# Забираем файлы (pageSize=1000 позволяет брать большими пачками)
results = service.files().list(
    q=query,
    fields="nextPageToken, files(id, name)",
    pageSize=1000 
).execute()

pdf_files = results.get('files', [])

# Создаем словарь связи {Имя_файла: ID_файла}
batch_mapping = {}
for f in pdf_files:
    batch_mapping[f['name']] = f['id']

# Сохраняем результат в JSON-файл
with open('pdf_ids_mapping.json', 'w', encoding='utf-8') as f:
    json.dump(batch_mapping, f, ensure_ascii=False, indent=4)

print(f"Готово. Найдено PDF файлов: {len(pdf_files)}")