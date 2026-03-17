python parser_drive.py --run --limit 1000
```
Читает `latest_versions.txt` → берёт имя файла → ищет в `drive_index.json` → подаёт Gemini через Drive URI → JSON граф.

**Одно что нужно сделать вручную** — скачать `credentials.json` из Google Cloud Console:
```
console.cloud.google.com
→ APIs & Services
→ Credentials
→ Create Credentials → OAuth 2.0 Client ID
→ Desktop App
→ Download JSON → сохранить рядом со скриптом как credentials.json
→ Включить Drive API: APIs & Services → Library → Google Drive API → Enable