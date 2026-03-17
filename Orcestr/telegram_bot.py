import json
import time
import requests
import datetime
import os
from google.cloud import pubsub_v1
# from google.cloud import firestore as firestore_lib  # Для Пути А (реальное время)

# Load Configuration
CONFIG_FILE = os.path.join(os.path.dirname(__file__), "config", "telegram_config.json")
PROJECT_ID = "vallround"
PUBSUB_TOPIC_TASKS = "tasks-new"
PUBSUB_SUBSCRIPTION_ALERTS = "alerts-sub"

# Запоминаем последнего собеседника (в памяти бота, до перезапуска)
# В будущем можно сохранять в конфиг или Firestore
LAST_AGENT = "Всем"

def load_config():
    if not os.path.exists(CONFIG_FILE):
        print(f"❌ Ошибка: Файл {CONFIG_FILE} не найден в текущей папке.")
        return None
    with open(CONFIG_FILE, "r") as f:
        return json.load(f)

config = load_config()
if not config:
    exit(1)

TOKEN = config["token"]
AUTHORIZED_CHAT_ID = str(config["chat_id"])
BASE_URL = f"https://api.telegram.org/bot{TOKEN}"

try:
    publisher = pubsub_v1.PublisherClient()
    subscriber = pubsub_v1.SubscriberClient()
except Exception as e:
    print(f"❌ Ошибка подключения к Google Cloud Pub/Sub: {e}")
    print("Убедитесь, что вы выполнили: gcloud auth application-default login")
    exit(1)

# ============================================================================
# [ВРЕМЕННОЕ ПРЕДЛОЖЕНИЕ ОТ OPUS] — Путь А: Ответы в реальном времени
# Раскомментируйте этот блок, чтобы бот мог отвечать на вопросы
# напрямую через Gemini API, используя контекст из Firestore.
# Требуется: pip install google-genai
# Бесплатный лимит Gemini API: 60 запросов в минуту.
# ============================================================================
#
# import google.genai as genai
#
# # Инициализация Firestore для чтения контекста
# db = firestore_lib.Client(project=PROJECT_ID)
#
# # Инициализация Gemini API (использует тот же gcloud auth)
# gemini_client = genai.Client()
#
# def get_firestore_context():
#     """Читает ключевые данные из Firestore для контекста LLM."""
#     context_parts = []
#     try:
#         # Читаем статус проекта
#         status = db.collection("state").document("current_status").get()
#         if status.exists:
#             context_parts.append(f"Текущий статус проекта: {json.dumps(status.to_dict(), ensure_ascii=False)}")
#         # Читаем суть проекта
#         core = db.collection("memory").document("project_core").get()
#         if core.exists:
#             context_parts.append(f"О проекте: {json.dumps(core.to_dict(), ensure_ascii=False)}")
#         # Читаем правила
#         rules = db.collection("memory").document("rules").get()
#         if rules.exists:
#             context_parts.append(f"Правила: {json.dumps(rules.to_dict(), ensure_ascii=False)}")
#     except Exception as e:
#         context_parts.append(f"(Ошибка чтения Firestore: {e})")
#     return "\n".join(context_parts)
#
# def ask_gemini_api(question):
#     """Отправляет вопрос в Gemini API с контекстом из Firestore."""
#     try:
#         context = get_firestore_context()
#         prompt = (
#             f"Ты — помощник проекта VAllround. Отвечай кратко, по-русски.\n"
#             f"Контекст из базы данных:\n{context}\n\n"
#             f"Вопрос пользователя: {question}"
#         )
#         response = gemini_client.models.generate_content(
#             model="gemini-2.0-flash",
#             contents=prompt
#         )
#         return response.text
#     except Exception as e:
#         return f"❌ Ошибка Gemini API: {e}"
#
# ============================================================================
# [КОНЕЦ ВРЕМЕННОГО ПРЕДЛОЖЕНИЯ ОТ OPUS]
# ============================================================================

# --- Bot Functions ---

def send_message(text):
    url = f"{BASE_URL}/sendMessage"
    payload = {"chat_id": AUTHORIZED_CHAT_ID, "text": text}
    try:
        # Устанавливаем таймаут для отправки сообщений, чтобы не зависать
        requests.post(url, json=payload, timeout=15)
    except requests.exceptions.Timeout:
        print(f"⏳ Время ожидания отправки сообщения в Telegram истекло.")
    except Exception as e:
        print(f"❌ Failed to send message to Telegram: {e}")

def get_updates(offset=None):
    url = f"{BASE_URL}/getUpdates"
    params = {"timeout": 30, "allowed_updates": ["message"]}
    if offset:
        params["offset"] = offset
    try:
        # Устанавливаем timeout=35 (чуть больше, чем timeout=30 для Long Polling сервера)
        response = requests.get(url, params=params, timeout=35)
        return response.json()
    except Exception as e:
        print(f"⏳ Telegram connection timeout/error: {e}")
        return None

def publish_task(agent, task_text):
    topic_path = publisher.topic_path(PROJECT_ID, PUBSUB_TOPIC_TASKS)
    message_dict = {
        "from": "TelegramBot",
        "to": agent,
        "task": task_text,
        "timestamp": datetime.datetime.now().isoformat()
    }
    data = json.dumps(message_dict).encode("utf-8")
    try:
        future = publisher.publish(topic_path, data)
        print(f"✅ Успешно отправлено в Pub/Sub (tasks-new). Msg ID: {future.result()}")
        return True
    except Exception as e:
        print(f"❌ Ошибка отправки в Pub/Sub: {e}")
        return False

def handle_command(text):
    cmd = text.strip()
    
    if cmd.lower() == "/start":
        return "👋 Привет! Я твой Облачный Бот VAllround.\nНапиши мне задачу, например:\n`opus, распарси ютуб`\nЯ передам её агентам через Google Cloud Pub/Sub."
    
    elif cmd.lower() == "/ping":
        return "🏓 Понг! Я на связи с Google Cloud Pub/Sub."
    
    elif cmd.lower() == "/status":
        now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        return f"🕒 Время бота: {now}\n💻 Подключен к GCP: {PROJECT_ID}\n✅ Переговорная (tasks-new) готова принимать задачи."

    # [ВРЕМЕННОЕ ПРЕДЛОЖЕНИЕ ОТ OPUS] — Путь А: Прямой ответ через Gemini API
    # Раскомментируйте, чтобы бот отвечал на вопросы в реальном времени.
    # elif cmd.lower().startswith("/ask "):
    #     question = cmd[5:].strip()
    #     send_message("🤔 Думаю...")
    #     answer = ask_gemini_api(question)
    #     return f"🧠 Ответ Gemini:\n{answer}"

    else:
        global LAST_AGENT
        # Парсим запрос. Ожидаем формат: "Опус, сделай то-то"
        parts = cmd.split(maxsplit=1)
        
        # Если первое слово похоже на имя (без пробелов, заканчивается запятой или просто короткое)
        if len(parts) > 1 and (parts[0].endswith(',') or len(parts[0]) <= 10):
            agent = parts[0].strip(' ,.:').lower()
            task_text = parts[1].strip()
            LAST_AGENT = agent # Запоминаем текущего собеседника
        else:
            # Если имя явно не указано, обращаемся к последнему собеседнику
            agent = LAST_AGENT
            task_text = cmd
            
        send_message(f"⏳ Передаю задачу агенту '{agent}' в облако...")
        if publish_task(agent, task_text):
            return f"✅ Задача передана в Переговорную (топик tasks-new)."
        else:
            return f"❌ Ошибка отправки в Pub/Sub. Проверьте консоль бота."

def listen_for_alerts_async():
    """Фоновое прослушивание алертов от Worker-ов"""
    subscription_path = subscriber.subscription_path(PROJECT_ID, PUBSUB_SUBSCRIPTION_ALERTS)
    
    def callback(message):
        try:
            data = json.loads(message.data.decode("utf-8"))
            sender = data.get("from", "Системы")
            alert_text = data.get("message", "Новое уведомление")
            
            print(f"🚨 Получен алерт из Pub/Sub от {sender}")
            text = f"🚨 УВЕДОМЛЕНИЕ от {sender}:\n{alert_text}"
            send_message(text)
            message.ack()
        except Exception as e:
            print(f"❌ Ошибка парсинга алерта: {e}")
            message.ack()

    try:
        subscriber.subscribe(subscription_path, callback=callback)
        print(f"🎧 Подписка на алерты ({PUBSUB_SUBSCRIPTION_ALERTS}) активирована.")
    except Exception as e:
        print(f"⚠️ Внимание: Подписка {PUBSUB_SUBSCRIPTION_ALERTS} не найдена. Бот не сможет получать ответы от агентов. {e}")

def main():
    print(f"🤖 VAllround Cloud Bot started. Listening for user {AUTHORIZED_CHAT_ID}...")
    send_message(f"✅ Облачный Агент запущен и интегрирован с GCP Pub/Sub!\nВремя: {datetime.datetime.now().strftime('%H:%M:%S')}")
    
    # Пытаемся запустить слушателя
    listen_for_alerts_async()
    
    last_update_id = None
    
    try:
        while True:
            updates = get_updates(last_update_id)
            
            if updates and "result" in updates:
                for update in updates["result"]:
                    last_update_id = update["update_id"] + 1
                    
                    if "message" in update:
                        msg = update["message"]
                        chat_id = str(msg.get("chat", {}).get("id"))
                        text = msg.get("text", "")
                        
                        # Security Check
                        if chat_id != AUTHORIZED_CHAT_ID:
                            print(f"⚠️ Unauthorized access attempt from {chat_id}")
                            continue
                            
                        print(f"📩 Telegram RECV: {text}")
                        if text:
                            response = handle_command(text)
                            if response:
                                send_message(response)
            
            time.sleep(1)
            
    except KeyboardInterrupt:
        print("\n🛑 Stopping bot...")
        send_message("🛑 Облачный бот остановлен (KeyboardInterrupt).")

if __name__ == "__main__":
    main()
