import os
import subprocess
import json
from datetime import datetime, timedelta
from google.cloud import firestore
import requests
from dotenv import load_dotenv

# Загрузка окружения
load_dotenv(r"C:\Users\Владимир\Desktop\VAllround_Labs\cloud\.env")

PROJECT_ID = "vallround"
PROJECTS_TO_CHECK = ["510978254142", "596688853350", "9886630941"]
TG_TOKEN = os.getenv("TELEGRAM_IMPORTANT_TOKEN")
TG_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

def send_tg_alert(message):
    if not TG_TOKEN or not TG_CHAT_ID: return
    url = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
    try:
        requests.post(url, json={"chat_id": TG_CHAT_ID, "text": message, "parse_mode": "Markdown"}, timeout=10)
    except: pass

def get_gcp_spend(project_num):
    """
    Пытается получить затраты через gcloud. 
    Внимание: требует прав Billing Viewer.
    """
    try:
        # Команда для получения стоимости по сервисам за вчера
        yesterday = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
        cmd = f"gcloud beta billing projects describe {project_num} --format=json"
        # Примечание: gcloud не дает прямой расход в $, только метаданные биллинга.
        # Для реальных расходов нужен экспорт в BigQuery или Billing API.
        # В данном прототипе мы будем использовать API мониторинга ресурсов если доступно.
        return 0.0 # Заглушка, так как прямой расход через CLI без BigQuery получить сложно
    except:
        return 0.0

def sync_all():
    db = firestore.Client(project=PROJECT_ID)
    doc_ref = db.collection("state").document("quotas")
    
    print(f"--- Morning Sync: {datetime.now()} ---")
    
    # 1. Считаем "внешние" траты (заглушка для ручного ввода или API)
    # Так как gcloud CLI не дает $ напрямую без BQ, мы будем ориентироваться на 
    # наши расчеты, но добавим поле для ручной корректировки.
    
    doc = doc_ref.get()
    if not doc.exists: return
    
    data = doc.to_dict()
    current_spent = data.get("total_spent", 0.0)
    locked = data.get("system_locked", False)
    
    report = f"📊 *Утренний отчет VAllround*\n"
    report += f"📅 Дата: {data.get('date')}\n"
    report += f"💰 Потрачено (расчетно): ${current_spent:.2f}\n"
    
    if locked:
        report += f"🛑 *СИСТЕМА ЗАБЛОКИРОВАНА*\n"
    elif current_spent > 4.50:
        report += f"⚠️ *ВНИМАНИЕ: Бюджет почти исчерпан!*\n"
    
    send_tg_alert(report)
    print("Отчет отправлен в Telegram.")

if __name__ == "__main__":
    sync_all()
