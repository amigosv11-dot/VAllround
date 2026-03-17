import os
import sys
import json
import time
from datetime import datetime, timezone
from dotenv import load_dotenv
import requests

load_dotenv()
BOT_TOKEN = os.getenv("TELEGRAM_SPAMMER_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

if not BOT_TOKEN or not CHAT_ID:
    print("Установите TELEGRAM_SPAMMER_TOKEN и TELEGRAM_CHAT_ID в .env файле.")
    sys.exit(1)

# Лимиты для алертов
ALERT_THRESHOLD = 50  # Предупреждать, когда осталось < 50 RPD
CHECK_INTERVAL_SECONDS = 300  # Проверять раз в 5 минут

def send_alert(message: str, silent: bool = False):
    """Отправляет сообщение через Telegram API."""
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": CHAT_ID,
        "text": message,
        "parse_mode": "HTML",
        "disable_notification": silent
    }
    try:
        requests.post(url, json=payload, timeout=10)
    except Exception as e:
        print(f"[{datetime.now().strftime('%H:%M:%S')}] Ошибка отправки алерта: {e}")

def get_quota_stats():
    """Получает статистику из quota_manager.py"""
    import subprocess
    try:
        result = subprocess.run(
            ["python", "cloud/quota_manager.py", "stats"], 
            capture_output=True, text=True, check=True
        )
        return json.loads(result.stdout)
    except Exception as e:
        print(f"Ошибка получения квот: {e}")
        return None

def main():
    print("="*60)
    print("🚨 АЛЕРТ-МЕНЕДЖЕР Запущен (Проверка базы квот каждые 5 мин)")
    print("="*60)
    
    alerted_models = set()
    last_date = ""

    # Отправляем сообщение о старте системы без звука
    send_alert("ℹ️ <b>VAllround Alert Bot запущен!</b>\nЯ буду следить за вашими квотами.", silent=True)

    try:
        while True:
            data = get_quota_stats()
            if data:
                current_date = data.get('date_utc', '')
                
                # Если наступил новый день по UTC (сброс квот) - очищаем историю алертов
                if current_date != last_date:
                    alerted_models.clear()
                    last_date = current_date
                    send_alert(f"🗓 <b>Новый день квот!</b> ({current_date})\nСчетчики сброшены, лимиты обновлены.", silent=True)

                models = data.get('models', {})
                for model, stats in models.items():
                    remaining = stats.get('remaining_rpd', 0)
                    
                    if remaining <= ALERT_THRESHOLD and remaining > 0 and model not in alerted_models:
                        # Внимание: Квота заканчивается
                        send_alert(f"⚠️ <b>КВОТА ЗАКАНЧИВАЕТСЯ!</b>\n\nМодель: {model}\nОсталось RPD: {remaining}", silent=False)
                        alerted_models.add(model)
                    
                    elif remaining <= 0 and f"{model}_empty" not in alerted_models:
                        # Квота закончилась
                        send_alert(f"🚨 <b>КВОТА ИСЧЕРПАНА!</b>\n\nМодель: {model} остановлена.\nЛимит в {stats['limit_rpd']} достигнут.", silent=False)
                        alerted_models.add(f"{model}_empty")

            time.sleep(CHECK_INTERVAL_SECONDS)
            
    except KeyboardInterrupt:
        print("\n[!] АЛЕРТ-МЕНЕДЖЕР остановлен.")

if __name__ == "__main__":
    main()
