import multiprocessing
import threading
import sqlite3
import google.generativeai as genai
from google.api_core import exceptions
import time
import os
import requests
import sys
import queue
from dotenv import load_dotenv

# ─── Подключение QuotaManager ─────────────────────────────────────────────────
# Добавляем путь к папке cloud, чтобы импортировать QuotaManager
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "cloud")))
from quota_manager import QuotaManager

# ─── Инициализация ────────────────────────────────────────────────────────────
load_dotenv(r"c:\Users\Владимир\Desktop\VAllround_Labs\.env")
TG_TOKEN = os.getenv("TELEGRAM_MANAGER_TOKEN")
TG_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

# Карта ключей для раздельного учета в QuotaManager
API_KEYS_MAP = {
    "key1_home": os.getenv("GEMINI_API_KEY_1"),
    "key2_work": os.getenv("GEMINI_API_KEY_2"),
    "key3_reserve": os.getenv("GEMINI_API_KEY_3")
}
# Убираем пустые
API_KEYS_MAP = {k: v for k, v in API_KEYS_MAP.items() if v}

DB_PATH       = r"c:\Users\Владимир\Desktop\VAllround_Labs\parsing_v6.db"
RESULTS_DIR   = r"c:\Users\Владимир\Desktop\VAllround_Labs\parsed_results"
MODEL_NAME    = "gemini-3.1-flash" 
NUM_WORKERS   = 2

if not os.path.exists(RESULTS_DIR):
    os.makedirs(RESULTS_DIR)

# ─── Функция проверки лимитов (Разведка) ──────────────────────────────────────
def check_actual_limits():
    """Проверяет реальный отклик ключей перед стартом, если система не заблокирована."""
    qm = QuotaManager()
    stats = qm.get_stats()
    if stats["system_locked"]:
        print("🛑 СИСТЕМА ЗАБЛОКИРОВАНА. Разведка отменена.")
        return False

    report = "🔍 **Отчет по лимитам API (Tier 1 Check):**\n"
    all_failed = True

    for key_id, key in API_KEYS_MAP.items():
        try:
            genai.configure(api_key=key)
            model = genai.GenerativeModel(MODEL_NAME)
            start_t = time.time()
            response = model.generate_content("ping", generation_config={"max_output_tokens": 1})
            latency = round(time.time() - start_t, 2)
            report += f"🔑 {key_id}: ✅ OK (Задержка: {latency}s)\n"
            all_failed = False
        except exceptions.ResourceExhausted:
            report += f"🔑 {key_id}: ❌ Исчерпан (429)\n"
        except exceptions.PermissionDenied:
            report += f"🔑 {key_id}: ⛔ ОШИБКА ДОСТУПА (Неверный ключ или биллинг отключен)\n"
        except Exception as e:
            report += f"🔑 {key_id}: ⚠️ Ошибка: {str(e)[:50]}\n"
    
    if TG_TOKEN and TG_CHAT_ID:
        try:
            requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage", 
                          json={"chat_id": TG_CHAT_ID, "text": report, "parse_mode": "Markdown"}, timeout=10)
        except: pass
    print(report)
    return not all_failed

# ─── Поток мониторинга ────────────────────────────────────────────────────────
def monitor_thread(result_queue, total_pending):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("PRAGMA journal_mode=WAL;")
    
    processed_count = 0
    
    while True:
        try:
            msg = result_queue.get()
        except EOFError:
            break
            
        if msg == "STOP": break

        if msg[0] == "alert":
            _, text = msg
            print(text)
            if TG_TOKEN and TG_CHAT_ID:
                try: requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage", json={"chat_id": TG_CHAT_ID, "text": text}, timeout=5)
                except: pass
            
        elif msg[0] == "db":
            _, f_path, status, err = msg
            cursor.execute("UPDATE parsing_history SET status=?, error_message=? WHERE file_path=?", (status, err, f_path))
            conn.commit()
            processed_count += 1
            
            if processed_count % 100 == 0: # Уменьшил до 100 для более частого контроля
                stats = f"📊 Прогресс: {processed_count}/{total_pending}\n"
                stats += f"Использован API, {processed_count} файлов обработано."
                if TG_TOKEN and TG_CHAT_ID:
                    try: requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage", json={"chat_id": TG_CHAT_ID, "text": f"🤖 [VAllround Харвестер]\n{stats}"}, timeout=5)
                    except: pass

    conn.close()

# ─── Основной воркер (ЗАЩИЩЕННЫЙ) ─────────────────────────────────────────────
def worker_process(f_queue, k_queue, res_queue, worker_id):
    tag = f"[W{worker_id}]"
    
    # Инициализация QuotaManager в каждом процессе
    from quota_manager import QuotaManager
    qm = QuotaManager()
    
    try:
        key_id, cur_key = k_queue.get(timeout=10)
    except: return

    genai.configure(api_key=cur_key)
    model = genai.GenerativeModel(MODEL_NAME)

    while True:
        try:
            file_path = f_queue.get_nowait()
        except queue.Empty: 
            break

        # 1. ЖЕСТКИЙ СТОП-КРАН ПЕРЕД КАЖДЫМ ЗАПРОСОМ
        if not qm.can_process(key_id):
            res_queue.put(("alert", f"🛑 {tag} Сработал СТОП-КРАН (бюджет) или лимит для {key_id}. Воркер остановлен!"))
            # Возвращаем файл в очередь, чтобы не потерять
            f_queue.put(file_path)
            break

        try:
            if not os.path.exists(file_path):
                res_queue.put(("db", file_path, "ERROR", "File not found"))
                continue

            with open(file_path, 'r', encoding='utf-8', errors='replace') as f:
                content = f.read()[:30000]

            response = model.generate_content(
                ["Извлеки текст. Ответ СТРОГО в JSON.", content],
                generation_config={"response_mime_type": "application/json"}
            )
            
            if not response.text:
                raise Exception("Empty API response (Возможно сработал фильтр безопасности)")

            res_path = os.path.join(RESULTS_DIR, os.path.basename(file_path) + ".json")
            with open(res_path, 'w', encoding='utf-8') as f:
                f.write(response.text)
            
            # 2. УЧЕТ ТРАТ. Считаем токены грубо: (вход + выход) / 3.5 символа на токен
            approx_tokens = int((len(content) + len(response.text)) / 3.5)
            qm.consume(key_id, approx_tokens)

            res_queue.put(("db", file_path, "SUCCESS", ""))
            
        except exceptions.ResourceExhausted:
            res_queue.put(("alert", f"⚠️ {tag} Лимит (429) на {key_id}. Отдыхаем 60с и меняем ключ."))
            f_queue.put(file_path) # Файл не сгорел, вернем его
            time.sleep(60) # Долгая пауза, чтобы не спамить
            
            # Ротация ключа
            k_queue.put((key_id, cur_key))
            key_id, cur_key = k_queue.get()
            genai.configure(api_key=cur_key)
            
        except exceptions.PermissionDenied as e:
            # ЭТО ИЗБЕЖИТ 45к ПУСТЫХ ЗАПРОСОВ! 403 ошибка значит ключ мертв/биллинг не пашет
            res_queue.put(("alert", f"🚨 КРИТИЧЕСКОЕ: {tag} ОШИБКА ДОСТУПА (403/PermissionDenied) на {key_id}! Ключ не валиден или нет биллинга. Воркер убит."))
            f_queue.put(file_path)
            break # СМЕРТЬ ВОРКЕРА, НИКАКОГО БЕСКОНЕЧНОГО ЦИКЛА
            
        except Exception as e:
            # Обычные ошибки парсинга (битый файл и тд) - идем дальше
            res_queue.put(("db", file_path, "ERROR", str(e)))

# ─── Старт ────────────────────────────────────────────────────────────────────
if __name__ == '__main__':
    if not check_actual_limits():
        print("❌ Все ключи мертвы или система заблокирована. Выход.")
        exit()
    
    if not os.path.exists(DB_PATH):
        print(f"Ошибка: База данных не найдена: {DB_PATH}")
        exit()
        
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='parsing_history'")
    if not cursor.fetchone():
        print("Ошибка: Таблица 'parsing_history' не найдена.")
        conn.close()
        exit()
        
    cursor.execute("SELECT file_path FROM parsing_history WHERE ocr_pending = 1")
    pending = [r[0] for r in cursor.fetchall()]
    conn.close()

    if not pending:
        print("Задач нет.")
        exit()

    f_q = multiprocessing.Queue()
    for p in pending: f_q.put(p)
    
    k_q = multiprocessing.Queue()
    for kid, kval in API_KEYS_MAP.items(): 
        k_q.put((kid, kval))
        
    res_q = multiprocessing.Queue()

    monitor = threading.Thread(target=monitor_thread, args=(res_q, len(pending)))
    monitor.start()

    procs = [multiprocessing.Process(target=worker_process, args=(f_q, k_q, res_q, i+1)) for i in range(NUM_WORKERS)]
    for p in procs: p.start()
    for p in procs: p.join()

    res_q.put("STOP")
    monitor.join()
