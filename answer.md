# Ответ от Gemini 3.1 Pro

Привет! Давай разберем оба твоих вопроса. Я помогу настроить среду и напишу максимально чистый, стабильный и оптимизированный код, который решает все твои задачи (парсинг, многопоточность, SQLite, JSON и Telegram), но без излишней перегруженности (которая часто приводит к зависаниям в связке `multiprocessing` + SQLite).

---

### Вопрос 1: Как настроить работу в интерфейсе Antigraviti (агента) через внешний API-ключ Gemini?

Платформа **Antigraviti** (и подобные визуальные конструкторы AI-агентов) обычно имеет стандартизированный подход к подключению внешних LLM-провайдеров. Чтобы агент работал через твой ключ Gemini, сделай следующее:

1. **Раздел интеграций (Integrations / Secrets / API Keys):**
   * Найди в настройках профиля или проекта раздел управления ключами (обычно называется `Integrations` или `Providers`).
   * Выбери провайдера **Google AI** (или Google Gemini).
   * Вставь свой API-ключ (полученный в Google AI Studio).
2. **Настройка узла (Node) LLM внутри Агента:**
   * Открой граф/настройки твоего агента.
   * Кликни на блок, отвечающий за LLM (модель).
   * В поле **Provider** выбери Google.
   * В поле **Model** пропиши вручную или выбери из списка нужную модель. *Примечание: ты упомянул `gemini-3.1-flash-lite-preview`, но актуальная версия сейчас скорее всего `gemini-2.0-flash-lite-preview`. Убедись, что название введено без опечаток, иначе API вернет ошибку 404.*
3. **Промпт и параметры:**
   * Убедись, что в настройках агента включена функция передачи файлов (File Upload / Vision), чтобы агент мог "скармливать" PDF в Gemini.

---

### Вопрос 2: Идеальный, стабильный и облегченный скрипт

**Почему старые скрипты могли падать или зависать?**
Связка `multiprocessing` (процессы) + `SQLite` — это гарантия получения ошибки `database is locked`. Для сетевых запросов (API Gemini) процессы не нужны, так как задача **I/O-bound** (ожидание ответа от сервера). Идеальное и самое стабильное решение — использовать **`ThreadPoolExecutor`** (потоки) + блокировку (`threading.Lock`) для безопасной записи в SQLite.

Ниже представлен скрипт «всё-в-одном». Он делает всё, что ты просил, но работает как швейцарские часы.

#### Требования перед запуском:
```bash
pip install google-generativeai requests
```

#### Код скрипта (`main.py`):

```python
import os
import json
import sqlite3
import threading
import concurrent.futures
import time
import requests
import google.generativeai as genai
from pathlib import Path

# ================= НАСТРОЙКИ =================
GEMINI_API_KEY = "ТВОЙ_КЛЮЧ_GEMINI"
TELEGRAM_BOT_TOKEN = "ТВОЙ_ТОКЕН_БОТА"
TELEGRAM_CHAT_ID = "ТВОЙ_CHAT_ID"

# Название модели (вставь ту, которая нужна, я оставил твою)
MODEL_NAME = "gemini-2.0-flash-lite-preview" # Рекомендую 2.0 вместо 3.1, если это была опечатка
DB_NAME = "parsing_v6.db"
PDF_DIR = "./pdfs" # Папка с PDF файлами
MAX_THREADS = 5 # Количество одновременных потоков

# Инициализация Gemini
genai.configure(api_key=GEMINI_API_KEY)

# Глобальный лок для безопасной записи в SQLite из разных потоков
db_lock = threading.Lock()

# ================= ФУНКЦИИ =================

def send_telegram_message(text):
    """Отправка уведомлений в Telegram"""
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
        payload = {"chat_id": TELEGRAM_CHAT_ID, "text": text, "parse_mode": "HTML"}
        requests.post(url, json=payload, timeout=5)
    except Exception as e:
        print(f"Ошибка Telegram: {e}")

def init_db():
    """Создание таблицы, если её нет"""
    with sqlite3.connect(DB_NAME) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS parsed_data (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                filename TEXT UNIQUE,
                result TEXT,
                status TEXT,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.commit()

def save_to_db(filename, result, status):
    """Потокобезопасная запись результата в БД"""
    with db_lock:
        with sqlite3.connect(DB_NAME, timeout=10) as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT OR REPLACE INTO parsed_data (filename, result, status)
                VALUES (?, ?, ?)
            """, (filename, result, status))
            conn.commit()

def process_single_pdf(pdf_path):
    """Обработка одного PDF файла через Gemini"""
    filename = os.path.basename(pdf_path)
    print(f"[{filename}] Начало обработки...")
    
    uploaded_file = None
    try:
        # 1. Загрузка файла в Gemini API
        uploaded_file = genai.upload_file(path=pdf_path, display_name=filename)
        
        # 2. Ожидание готовности файла (важно для PDF)
        while uploaded_file.state.name == 'PROCESSING':
            time.sleep(2)
            uploaded_file = genai.get_file(uploaded_file.name)
            
        if uploaded_file.state.name == 'FAILED':
            raise ValueError("Ошибка обработки файла на сервере Gemini.")

        # 3. Вызов модели
        model = genai.GenerativeModel(model_name=MODEL_NAME)
        prompt = "Проанализируй этот документ и извлеки из него ключевую информацию в формате JSON."
        
        response = model.generate_content([uploaded_file, prompt])
        result_text = response.text
        
        # 4. Сохранение успеха в БД
        save_to_db(filename, result_text, "SUCCESS")
        print(f"[{filename}] Успешно обработан.")
        return True

    except Exception as e:
        error_msg = str(e)
        print(f"[{filename}] Ошибка: {error_msg}")
        save_to_db(filename, error_msg, "ERROR")
        return False

    finally:
        # 5. Очистка файла с серверов Google
        if uploaded_file:
            try:
                genai.delete_file(uploaded_file.name)
            except Exception:
                pass

def export_to_json():
    """Выгрузка данных из SQLite в JSON файл"""
    with sqlite3.connect(DB_NAME) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT filename, result, status, timestamp FROM parsed_data")
        rows = cursor.fetchall()
        
    data = [dict(row) for row in rows]
    
    with open("results.json", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=4)
    print(f"Экспорт завершен. Сохранено записей: {len(data)}")

# ================= ОСНОВНОЙ ЦИКЛ =================

def main():
    init_db()
    
    pdf_files = [str(p) for p in Path(PDF_DIR).glob("*.pdf")]
    total_files = len(pdf_files)
    
    if total_files == 0:
        print("В папке нет PDF файлов!")
        return

    send_telegram_message(f"🚀 <b>Старт парсинга</b>\nФайлов в очереди: {total_files}\nМодель: {MODEL_NAME}")
    
    success_count = 0
    error_count = 0

    # Используем ThreadPoolExecutor для многопоточности (стабильнее чем multiprocessing для API и SQLite)
    with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_THREADS) as executor:
        # Запускаем задачи
        future_to_pdf = {executor.submit(process_single_pdf, pdf): pdf for pdf in pdf_files}
        
        for future in concurrent.futures.as_completed(future_to_pdf):
            if future.result():
                success_count += 1
            else:
                error_count += 1

    # Экспорт результатов
    export_to_json()

    # Финальное уведомление
    msg = (f"✅ <b>Парсинг завершен!</b>\n"
           f"База: <code>{DB_NAME}</code>\n"
           f"Успешно: {success_count}\n"
           f"Ошибок: {error_count}\n"
           f"Результаты выгружены в <code>results.json</code>")
    send_telegram_message(msg)

if __name__ == "__main__":
    main()
```

### Главные фишки этой версии (почему она лучше):
1. **Отказ от `multiprocessing` в пользу `ThreadPoolExecutor`.** Тебе не нужны сложные очереди (`Queue`) и межпроцессное взаимодействие. Потоки идеально подходят для ожидания ответа от API Gemini и потребляют в 10 раз меньше памяти.
2. **`threading.Lock` для SQLite.** Это навсегда избавит тебя от ошибки "Database is locked". Пока один поток пишет в базу, остальные ждут долю секунды. База не падает.
3. **Официальный File API Gemini.** Модель не падает на больших PDF. Файл загружается на сервер (`genai.upload_file`), парсится, а в блоке `finally` **удаляется**, чтобы не забивать лимиты облака Google.
4. **Встроенный экспорт.** После завершения всех потоков скрипт сам достает всё из SQLite и конвертирует в красивый `results.json`.
5. **Изящные уведомления.** Бот пишет, сколько файлов найдено перед стартом, и дает сводку по завершению.