import os
import json
import sqlite3
import threading
import concurrent.futures
import time
import requests
import google.generativeai as genai
from pathlib import Path
from itertools import cycle
from google.api_core import exceptions

from dotenv import load_dotenv

# Загружаем переменные из .env в корне проекта
load_dotenv()

# ================= НАСТРОЙКИ (КОНФИГУРАЦИЯ) =================
# Список ваших ключей для поочередной смены
API_KEYS = [
    os.getenv("GEMINI_API_KEY_1"),
    os.getenv("GEMINI_API_KEY_2"),
    os.getenv("GEMINI_API_KEY_3")
]
# Убираем None, если какой-то ключ не загрузился
API_KEYS = [k for k in API_KEYS if k]

# Итератор для циклической смены ключей
keys_cycle = cycle(API_KEYS)

# Модели 3.1 как вы просили
MODEL_FLASH = "models/gemini-3.1-flash-lite-preview"
MODEL_PRO = "models/gemini-3.1-pro-preview"

# Настройки путей
DB_PATH = r"c:\Users\Владимир\Desktop\VAllround_Labs\parsing_v6.db"
RESULTS_BASE = r"c:\Users\Владимир\Desktop\VAllround_Labs\Results_v6"

# Настройки Telegram
TG_TOKEN = os.getenv("TELEGRAM_MANAGER_TOKEN")
TG_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

MAX_THREADS = 4 # Оптимально для Pro ключа, чтобы не словить лимит
PROMPT = "Это инженерный документ. Извлеки абсолютно весь текст, сохранив структуру таблиц и KKS коды максимально точно."

# Локи для многопоточности
db_lock = threading.Lock()
key_lock = threading.Lock()

# ================= СЛУЖЕБНЫЕ ФУНКЦИИ =================

def send_tg(text):
    """Отправка уведомления в Telegram"""
    try:
        url = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
        payload = {"chat_id": TG_CHAT_ID, "text": f"🤖 <b>Antigravity Parser:</b>\n{text}", "parse_mode": "HTML"}
        requests.post(url, json=payload, timeout=10)
    except: pass

def get_next_client():
    """Берет следующий API ключ из списка"""
    with key_lock:
        key = next(keys_cycle)
        return genai.Client(api_key=key)

def update_db(file_path, status, error=None, result_path=None):
    """Потокобезопасное обновление БД"""
    with db_lock:
        with sqlite3.connect(DB_PATH, timeout=20) as conn:
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE parsing_history 
                SET status=?, error_message=?, text_output_path=?, ocr_pending=0, ocr_used=1, last_scanned=datetime('now')
                WHERE file_path=?
            """, (status, error, result_path, file_path))
            conn.commit()

# ================= ГЛАВНАЯ ЛОГИКА =================

def process_file(task):
    """Функция обработки одного файла (выполняется в потоке)"""
    file_path = task['file_path']
    block = task['block']
    file_name = os.path.basename(file_path)
    
    # Решаем какую модель использовать (Pro для тяжелых или по умолчанию Flash)
    # Если в пути есть 'Генплан' или файл большой - можно ставить Pro
    current_model = MODEL_PRO if "Генплан" in file_name or os.path.getsize(file_path) > 10*1024*1024 else MODEL_FLASH
    
    client = get_next_client()
    
    print(f"[*] {file_name} -> {current_model.split('/')[-1]}")
    
    uploaded_file = None
    try:
        # 1. Загрузка через File API (самый надежный способ для PDF)
        # Примечание: старые SDK использовали genai.upload_file, новые (как у вас) client.files.upload
        # Адаптируем под текущий установленный SDK
        try:
            from google.genai import types
            uploaded_file = client.files.upload(path=file_path)
            
            # Ждем готовности
            while uploaded_file.state.name == "PROCESSING":
                time.sleep(2)
                uploaded_file = client.files.get(name=uploaded_file.name)
            
            # Генерация контента
            response = client.models.generate_content(
                model=current_model,
                contents=[uploaded_file, PROMPT]
            )
        except:
            # Откат на упрощенный метод если SDK старой версии
            genai.configure(api_key=client._api_key)
            model = genai.GenerativeModel(current_model)
            # Загрузка через старый метод
            raw_file = genai.upload_file(file_path)
            while raw_file.state.name == "PROCESSING": time.sleep(2); raw_file = genai.get_file(raw_file.name)
            response = model.generate_content([raw_file, PROMPT])

        text_result = response.text
        
        # 2. Сохранение результата
        out_dir = Path(RESULTS_BASE) / block / "text"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_file = out_dir / f"{Path(file_name).stem}.txt"
        
        with open(out_file, "w", encoding="utf-8") as f:
            f.write(text_result)
        
        update_db(file_path, "SUCCESS", result_path=str(out_file))
        print(f"  [V] Готово: {file_name}")
        return True

    except Exception as e:
        err_str = str(e)
        print(f"  [X] Ошибка {file_name}: {err_str}")
        update_db(file_path, "ERROR", error=err_str)
        if "quota" in err_str.lower():
            send_tg(f"⚠️ Лимит ключа исчерпан на файле {file_name}. Переключаюсь...")
        return False

def main():
    if not os.path.exists(DB_PATH):
        print(f"Ошибка: БД не найдена по пути {DB_PATH}")
        return

    # 1. Получаем список задач
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT file_path, block FROM parsing_history WHERE ocr_pending = 1 LIMIT 5000")
        tasks = [dict(r) for r in cursor.fetchall()]

    if not tasks:
        print("Задач для OCR не найдено.")
        return

    total = len(tasks)
    send_tg(f"🚀 Старт парсинга 50к (в пачке {total} задач).\nИспользую поочередно {len(API_KEYS)} ключей.")

    # 2. Запуск пула потоков
    start_time = time.time()
    success_count = 0
    
    with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_THREADS) as executor:
        futures = {executor.submit(process_file, task): task for task in tasks}
        
        for i, future in enumerate(concurrent.futures.as_completed(futures), 1):
            if future.result():
                success_count += 1
            
            if i % 50 == 0:
                print(f">>> Прогресс: {i}/{total} (Успешно: {success_count})")

    duration = (time.time() - start_time) / 60
    msg = f"🏁 ОБРАБОТКА ЗАВЕРШЕНА!\nУспешно: {success_count}\nВремя: {duration:.1f} мин."
    print(msg)
    send_tg(msg)

if __name__ == "__main__":
    main()
