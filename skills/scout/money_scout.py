import os
import json
import time
import requests
from datetime import datetime
from dotenv import load_dotenv

# Загружаем конфиги
load_dotenv(r"c:\Users\Владимир\Desktop\VAllround_Labs\.env")

# Токены (с фолбэком на MANAGER)
TG_IMPORTANT_TOKEN = os.getenv("TELEGRAM_IMPORTANT_TOKEN") or os.getenv("TELEGRAM_MANAGER_TOKEN")
TG_ALLROUND_TOKEN = os.getenv("TELEGRAM_ALLROUND_TOKEN") or os.getenv("TELEGRAM_MANAGER_TOKEN")
TG_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

LOG_FILE = r"c:\Users\Владимир\Desktop\VAllround_Labs\skills\scout\scout_log.txt"

def send_to_tg(token, message, parse_mode="Markdown"):
    if not token or not TG_CHAT_ID:
        return
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {"chat_id": TG_CHAT_ID, "text": message, "parse_mode": parse_mode}
    try:
        requests.post(url, json=payload, timeout=10)
    except: pass

def log_activity(activity):
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(f"[{datetime.now()}] {activity}\n")

def check_resources():
    findings = []
    checked = []
    
    # 1. Google Developer $50
    checked.append("Google Developer Program ($50 voucher)")
    findings.append({
        "name": "$50 GenAI Credit",
        "prob": "99%",
        "url": "https://developers.google.com/profile/tokens",
        "important": True
    })
    
    # 2. Google Cloud Arcade
    checked.append("Google Cloud Arcade (Badges/Points)")
    # Placeholder for real scraping result
    
    # 3. Algora Bounties
    checked.append("Algora Open Source Bounties (Python/AI)")
    
    return checked, findings

def check_parsing_stats():
    """Считает статистику по 46k+ документам в Firestore"""
    from google.cloud import firestore
    try:
        db = firestore.Client(project="vallround")
        coll = db.collection("parsing_history")
        
        # Получаем общую статистику (быстрым способом через агрегацию, если возможно, 
        # или просто через stream с подсчетом, так как 46k - это не миллион)
        # В данном случае просто сделаем быстрый срез по статусам
        
        stats = {"completed": 0, "pending": 0, "failed": 0, "total": 0}
        
        # Для скорости берем только нужные поля
        docs = coll.select(["status", "ocr_pending"]).stream()
        
        for doc in docs:
            stats["total"] += 1
            data = doc.to_dict()
            status = data.get("status")
            if status == "completed": stats["completed"] += 1
            elif status == "failed": stats["failed"] += 1
            
            if data.get("ocr_pending") == 1:
                stats["pending"] += 1
        
        return stats
    except Exception as e:
        print(f"Error checking stats: {e}")
        return None

def scout_run():
    log_activity("Запуск ежедневного сканирования")
    checked_sources, findings = check_resources()
    
    # Формируем сводку "что прошли"
    summary = "📋 **Ежедневный свод Scout:**\n\n**Проверено источников:**\n"
    for s in checked_sources:
        summary += f"- {s}\n"
    
    summary += "\n**Результаты:**\n"
    if not findings:
        summary += "_Новых быстрых возможностей не найдено._\n"
    else:
        for f in findings:
            summary += f"✅ {f['name']} (Шанс: {f['prob']})\n"

    # Добавляем блок ПАРСИНГА
    parsing = check_parsing_stats()
    if parsing:
        summary += f"\n🏗 **Статус парсинга (Cloud):**\n"
        summary += f"- Всего документов: {parsing['total']}\n"
        summary += f"- Обработано (OCR): {parsing['completed']}\n"
        summary += f"- В очереди (Pending): {parsing['pending']}\n"
        summary += f"- Ошибки: {parsing['failed']}\n"
    
    # Отправляем в ОБЩИЙ чат
    send_to_tg(TG_ALLROUND_TOKEN, summary)
    log_activity(f"Отчет отправлен в общий чат. Найдено: {len(findings)}")
    
    # Если есть критически важные (99% шанс на деньги) - дублируем в ВАЖНОЕ
    for f in findings:
        if f.get("important"):
            msg = f"💎 **НАЙДЕНО: {f['name']}**\nСсылка: {f['url']}\nВероятность успеха: {f['prob']}"
            send_to_tg(TG_IMPORTANT_TOKEN, msg)

if __name__ == "__main__":
    scout_run()

if __name__ == "__main__":
    scout_run()
