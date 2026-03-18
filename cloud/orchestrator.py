#!/usr/bin/env python3
"""
VAllround Unified Telegram Orchestrator v3
============================================
Объединяет функции 3 ботов в один надёжный процесс:
  - telegram_bot.py     → Pub/Sub маршрутизация + алерты
  - telegram_manager.py → кнопки, квоты, буфер мыслей, /ask, /cmd
  - telegram_spammer.py → фоновый мониторинг квот

v3 изменения:
  - Labs бот (865) = основной polling-бот
  - Important бот (875) = HTTP API для алертов квот (send_important_alert)
  - Gemini Flash ответы через GEMINI_API_KEY_3 (3-й ключ)
  - QUOTA_ALERT_PERCENT вместо фиксированного порога

Развёртывание: systemd сервис на Linux VM (tg-bot-vm)
"""

import os
import sys
import json
import asyncio
import logging
import datetime
from pathlib import Path
import requests as http_requests

from telegram import Update, ReplyKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes

# ──────────── Конфигурация ────────────

# Путь к .env: сначала ищем рядом с собой, потом в config/
SCRIPT_DIR = Path(__file__).parent.resolve()
ENV_LOCATIONS = [SCRIPT_DIR / ".env", SCRIPT_DIR / "config" / ".env"]

try:
    from dotenv import load_dotenv
    for env_path in ENV_LOCATIONS:
        if env_path.exists():
            load_dotenv(env_path)
            break
except ImportError:
    pass  # Переменные окружения могут быть заданы через systemd

# Конфиг JSON (наследие telegram_bot.py)
CONFIG_FILE = SCRIPT_DIR / "config" / "telegram_config.json"

# Токены и ID чатов (подтверждено 2026-03-09)
# Labs бот (865) = рабочий чат, Important бот (875) = алерты
BOT_TOKEN = os.getenv("TELEGRAM_LABS_TOKEN") or os.getenv("TELEGRAM_MANAGER_TOKEN")
LABS_CHAT_ID = int(os.getenv("TELEGRAM_CHAT_ID", "1478530512"))

IMPORTANT_BOT_TOKEN = os.getenv("TELEGRAM_IMPORTANT_TOKEN")
IMPORTANT_CHAT_ID = LABS_CHAT_ID  # один и тот же чат-пользователь, разные боты

# Фолбэк на JSON-конфиг если .env не настроен
if not BOT_TOKEN and CONFIG_FILE.exists():
    with open(CONFIG_FILE) as f:
        cfg = json.load(f)
        BOT_TOKEN = cfg.get("labs_token") or cfg.get("token")
        IMPORTANT_BOT_TOKEN = IMPORTANT_BOT_TOKEN or cfg.get("important_token")

if not BOT_TOKEN:
    print("❌ Не найдены TELEGRAM_LABS_TOKEN и TELEGRAM_MANAGER_TOKEN!")
    print("   Задайте их в .env или config/telegram_config.json")
    sys.exit(1)

PROJECT_ID = os.getenv("PROJECT_ID", "vallround")
PUBSUB_TOPIC_TASKS = "tasks-new"
PUBSUB_SUBSCRIPTION_ALERTS = "alerts-sub"

# Мониторинг квот
QUOTA_CHECK_INTERVAL = 300  # секунд (5 мин)
QUOTA_ALERT_PERCENT = 0.30  # алерт при < 30% остатка

logging.basicConfig(
    format='%(asctime)s [Orchestrator] %(levelname)s: %(message)s',
    level=logging.INFO
)
logger = logging.getLogger("orchestrator")

# ──────────── QuotaManager (прямой импорт) ────────────

# Добавляем путь к cloud-модулям (для QuotaManager, TaskQueue и т.д.)
CLOUD_MODULE_PATHS = [
    str(SCRIPT_DIR),                          # если orchestrator.py лежит рядом с quota_manager.py
    str(SCRIPT_DIR / "cloud"),                # если лежит уровнем выше
    str(SCRIPT_DIR.parent / "01.Парсинг" / "cloud"),  # для локальной разработки
]
for p in CLOUD_MODULE_PATHS:
    if p not in sys.path:
        sys.path.insert(0, p)

_qm = None  # Ленивая инициализация

def get_qm():
    global _qm
    if _qm is None:
        try:
            from quota_manager import QuotaManager
            _qm = QuotaManager()
        except Exception as e:
            logger.warning(f"QuotaManager недоступен: {e}")
    return _qm

# ──────────── Pub/Sub ────────────

_publisher = None
_subscriber = None

def _init_pubsub():
    global _publisher, _subscriber
    try:
        from google.cloud import pubsub_v1
        _publisher = pubsub_v1.PublisherClient()
        _subscriber = pubsub_v1.SubscriberClient()
        logger.info("Pub/Sub клиенты инициализированы.")
        return True
    except Exception as e:
        logger.warning(f"Pub/Sub недоступен: {e}")
        return False

def publish_task(agent: str, task_text: str) -> bool:
    if not _publisher:
        return False
    topic_path = _publisher.topic_path(PROJECT_ID, PUBSUB_TOPIC_TASKS)
    message_dict = {
        "from": "Orchestrator",
        "to": agent,
        "task": task_text,
        "timestamp": datetime.datetime.now().isoformat()
    }
    data = json.dumps(message_dict).encode("utf-8")
    try:
        future = _publisher.publish(topic_path, data)
        future.result(timeout=10)
        return True
    except Exception as e:
        logger.error(f"Ошибка Pub/Sub publish: {e}")
        return False

# ──────────── Клавиатура ────────────

KEYBOARD = ReplyKeyboardMarkup(
    [["📊 Квоты", "📋 Статус"], ["🟢 Запуск", "🔴 Стоп"]],
    resize_keyboard=True
)

# ──────────── Глобальный стейт ────────────

user_thoughts_buffer = []
agent_name = "Флеш"  # По умолчанию
LAST_AGENT = "всем"

# ──────────── Проверка доступа ────────────

async def check_access(update: Update) -> bool:
    if update.effective_chat.id != LABS_CHAT_ID:
        await update.message.reply_text("🚫 Доступ запрещен.")
        return False
    return True

# ──────────── Команды ────────────

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Приветствие и показ кнопок"""
    if not await check_access(update): return
    
    keyboard = [
        ["🚀 Opus Ask", "🧠 Мысли"],
        ["🏷 Сменить имя", "📊 Квоты"]
    ]
    reply_markup = ReplyKeyboardMarkup(keyboard, resize_keyboard=True)
    
    await update.message.reply_text(
        f"👋 Привет! Я твой оркестратор **{agent_name}**.\n\n"
        "Я управляю квотами и помогаю с парсингом чертежей.\n"
        "Используй кнопки ниже для быстрого доступа.",
        reply_markup=reply_markup,
        parse_mode="Markdown"
    )

async def cmd_set_name_choice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Предлагает выбрать имя"""
    if not await check_access(update): return
    
    keyboard = [["Флеш", "Джемени"]]
    reply_markup = ReplyKeyboardMarkup(keyboard, resize_keyboard=True, one_time_keyboard=True)
    
    await update.message.reply_text(
        "Как мне себя называть?",
        reply_markup=reply_markup
    )

async def get_main_keyboard():
    """Возвращает основную клавиатуру"""
    keyboard = [
        ["🚀 Opus Ask", "🧠 Мысли"],
        ["🏷 Сменить имя", "📊 Квоты"]
    ]
    return ReplyKeyboardMarkup(keyboard, resize_keyboard=True)

async def cmd_ping(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await check_access(update): return
    pubsub_ok = "✅" if _publisher else "❌"
    qm = get_qm()
    firestore_ok = "✅" if (qm and qm.db) else "❌ (local mode)"
    important_ok = "✅" if IMPORTANT_BOT_TOKEN else "❌"
    await update.message.reply_text(
        f"🏓 Понг (v3)!\n"
        f"   Pub/Sub: {pubsub_ok}\n"
        f"   Firestore: {firestore_ok}\n"
        f"   Important бот: {important_ok}\n"
        f"   Ключ: KEY_3\n"
        f"   VM: {os.uname().nodename if hasattr(os, 'uname') else os.getenv('COMPUTERNAME', '?')}",
        reply_markup=await get_main_keyboard()
    )

async def cmd_quotas(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await check_access(update): return
    try:
        qm = get_qm()
        if not qm:
            await update.message.reply_text("⚠ QuotaManager недоступен.", reply_markup=KEYBOARD)
            return

        data = qm.get_stats()
        msg = f"📅 Дата (UTC): {data.get('date_utc', 'N/A')}\n\n"

        for key_id, key_info in data.get('keys', {}).items():
            name = key_info.get('name', key_id)
            msg += f"🔑 <b>{name}</b>\n"

            for model, stats in key_info.get('models', {}).items():
                if stats['used'] > 0 or model in ["flash", "pro"]:
                    label = model.upper()
                    if stats['type'].startswith('rolling'):
                        label += " (5ч)"
                    msg += f"  🔹 {label}: {stats['used']}/{stats['limit']} (ост: {stats['rem']})\n"
            msg += "\n"

        await update.message.reply_html(msg, reply_markup=KEYBOARD)
    except Exception as e:
        await update.message.reply_text(f"❌ Ошибка квот: {e}", reply_markup=KEYBOARD)

async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await check_access(update): return
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    buf_size = len(user_thoughts_buffer)
    buf_chars = sum(len(t) for t in user_thoughts_buffer)
    await update.message.reply_text(
        f"🕒 Время: {now}\n"
        f"💻 GCP: {PROJECT_ID}\n"
        f"📝 Буфер мыслей: {buf_size} записей ({buf_chars} символов)\n"
        f"💬 Последний агент: {LAST_AGENT}\n"
        f"🔑 Активный квота: Opus Pro",
        reply_markup=await get_main_keyboard()
    )

async def cmd_ask(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Отправляет накопленный буфер мыслей в Gemini Pro (через Opus Quota)"""
    if not await check_access(update): return
    global user_thoughts_buffer

    if not user_thoughts_buffer:
        await update.message.reply_text("📭 Буфер мыслей пуст. Начните с 'мысль ...' или 'запиши ...'")
        return

    # Формируем промпт
    full_prompt = "Контекст из моих предыдущих разрозненных мыслей/записок:\n"
    for i, thought in enumerate(user_thoughts_buffer, 1):
        full_prompt += f"\n--- Мысль {i} ---\n{thought}\n"

    question = " ".join(context.args) if context.args else ""
    if question:
        full_prompt += f"\n\nВОПРОС: {question}"
    else:
        full_prompt += "\n\nПроанализируй все мысли выше и выдай структурный ответ."

    await update.message.reply_text("🤔 Opus (Pro) принимает мысли... (выделенная квота)")

    # Вызываем через унифицированный метод (Flash несёт квоту для Pro)
    try:
        answer = await get_gemini_response(
            prompt=full_prompt, 
            model_name="gemini-1.5-pro", 
            use_opus_quota=True
        )

        # Отправка (разбивка по 4000 символов)
        if isinstance(answer, str):
            for i in range(0, len(answer), 4000):
                await update.message.reply_text(answer[i:i+4000])
        else:
            await update.message.reply_text(f"⚠️ Получен неожиданный тип ответа: {type(answer)}")

        user_thoughts_buffer.clear()
        await update.message.reply_text("🧹 Буфер очищен.")
    except Exception as e:
        await update.message.reply_text(f"❌ Ошибка при обработке: {e}")

async def cmd_clear_buffer(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await check_access(update): return
    global user_thoughts_buffer
    user_thoughts_buffer.clear()
    await update.message.reply_text("🧹 Буфер мыслей очищен.", reply_markup=await get_main_keyboard())

async def cmd_exec(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Выполнение shell-команд на ВМ"""
    if not await check_access(update): return
    command = " ".join(context.args) if context.args else ""
    if not command:
        await update.message.reply_text("⚠ Укажите команду: /cmd <команда>")
        return

    await update.message.reply_text(f"⚙ Выполняю: `{command}`", parse_mode="Markdown")
    try:
        import subprocess
        result = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=30)
        output = result.stdout or result.stderr or "[Вывода нет]"
        if len(output) > 4000:
            output = output[:4000] + "\n...[обрезано]"
        await update.message.reply_text(f"```\n{output}\n```", parse_mode="Markdown")
    except subprocess.TimeoutExpired:
        await update.message.reply_text("⏱ Команда превысила таймаут (30с)")
    except Exception as e:
        await update.message.reply_text(f"❌ Ошибка: {e}")

# ──────────── Обработка текста ────────────

async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global user_thoughts_buffer, LAST_AGENT
    if not await check_access(update): return

    text = update.message.text
    lower = text.strip().lower()

    # 1. Буфер мыслей (ПРИОРИТЕТ — проверяется первым!)
    thought_prefixes = ["мысль", "запиши", "запомни", "идея", "сохрани"]
    if any(lower.startswith(p) for p in thought_prefixes):
        user_thoughts_buffer.append(text)
        n = len(user_thoughts_buffer)
        chars = sum(len(t) for t in user_thoughts_buffer)
        await update.message.reply_text(
            f"📌 Записал в буфер ({n} записей, {chars} символов).\n"
            f"/ask [вопрос] — отправить в Gemini Pro\n"
            f"/clear_buffer — очистить",
            reply_markup=KEYBOARD
        )
        return

    # 2. Кнопки клавиатуры
    if text == "📊 Квоты":
        return await cmd_quotas(update, context)
    if text == "📋 Статус":
        return await cmd_status(update, context)
    if text == "🟢 Запуск":
        return await update.message.reply_text("⚠ Запуск кластера — выполните на ПК:\npython run_workers.py", reply_markup=KEYBOARD)
    if text == "🔴 Стоп":
        return await update.message.reply_text("⚠ Остановка кластера — закройте процессы на ПК", reply_markup=KEYBOARD)

    # 2. Обработка кнопок
    if text == "🚀 Opus Ask":
        await cmd_ask(update, context)
        return
    if text == "🧠 Мысли":
        await update.message.reply_text(f"📝 В буфере {len(user_thoughts_buffer)} мыслей. Отправь 'мысль ...' чтобы добавить.")
        return
    if text == "🏷 Сменить имя":
        await cmd_set_name_choice(update, context)
        return
    if text == "Флеш":
        global agent_name
        agent_name = "Флеш"
        await update.message.reply_text(f"✅ Принято! Теперь я — {agent_name}.", reply_markup=await get_main_keyboard())
        return
    if text == "Джемени":
        agent_name = "Джемени"
        await update.message.reply_text(f"✅ Принято! Теперь я — {agent_name}.", reply_markup=await get_main_keyboard())
        return
    if text == "📊 Статус":
        await cmd_status(update, context)
        return

    # 3. Любой другой текст → ответ через Gemini Flash (KEY_3)
    await answer_flash(update, text)

async def get_gemini_response(prompt, history=None, model_name="gemini-1.5-flash", use_opus_quota=False):
    """
    Получает ответ от Gemini, выбирая квоту.
    """
    # Выбор ключа: Opus квота (Account 3 / tvinarena123) или обычная
    if use_opus_quota or "pro" in model_name:
        api_key = os.getenv("GEMINI_API_KEY_3") or os.getenv("MCP_TOKEN")
        target_model = model_name if "pro" in model_name else "gemini-1.5-pro"
        source_label = "Opus Pro Pool (AI Pro)"
    else:
        api_key = os.getenv("GEMINI_API_KEY") 
        target_model = model_name
        source_label = "Standard Pool"

    if not api_key:
        # Пытаемся взять любой доступный
        api_key = os.getenv("GEMINI_API_KEY_3")
        source_label = "Fallback to Key 3"

    try:
        from google import genai
        client = genai.Client(api_key=api_key)
        
        loop = asyncio.get_running_loop()
        # В v3.x используется genai.Client, вызов отличается от GenerativeModel
        response = await loop.run_in_executor(
            None,
            lambda: client.models.generate_content(model=target_model, contents=prompt)
        )
        
        # Списываем в QuotaManager
        qm = get_qm()
        if qm and response.usage_metadata:
            tokens = getattr(response.usage_metadata, 'total_token_count', 0)
            key_id = "flash3" if (use_opus_quota or "pro" in model_name) else "flash1"
            qm.consume(key_id, tokens=tokens)
        
        return response.text
    except Exception as e:
        logger.error(f"Gemini error ({source_label}): {e}")
        return f"❌ Ошибка Gemini ({source_label}): {str(e)}"

async def answer_flash(update: Update, question: str):
    # Используем 3-й ключ по умолчанию
    api_key = os.getenv("GEMINI_API_KEY_3")

    try:
        from google import genai
        client = genai.Client(api_key=api_key)
        loop = asyncio.get_running_loop()
        resp = await loop.run_in_executor(None, lambda: client.models.generate_content(
            model='gemini-3-flash-preview',
            contents=f"Ты — ассистент VAllround. Ответ кратко.\n\n{question}"
        ))
        await update.message.reply_text(resp.text)
    except Exception as e:
        await update.message.reply_text(f"❌ Flash: {e}")

# ──────────── Important бот (алерты со звуком) ────────────

def send_important_alert(text: str):
    """Шлёт алерт через Important бот (875) — HTTP API напрямую"""
    token = IMPORTANT_BOT_TOKEN
    if not token:
        logger.warning("IMPORTANT_BOT_TOKEN не задан, алерт пропущен")
        return False
    try:
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        r = http_requests.post(url, json={
            "chat_id": IMPORTANT_CHAT_ID,
            "text": text,
            "parse_mode": "HTML"
        }, timeout=10)
        return r.json().get("ok", False)
    except Exception as e:
        logger.error(f"Important alert error: {e}")
        return False

# ──────────── Мониторинг ────────────

async def quota_monitor(app: Application):
    """Мониторинг квот каждые 5 минут — алерты через Important бот"""
    alerted = set()
    last_date = ""

    await asyncio.sleep(10)  # Даём боту время на запуск
    logger.info("🚨 Фоновый мониторинг квот запущен.")

    while True:
        try:
            qm = get_qm()
            if qm:
                data = qm.get_stats()
                current_date = data.get('date_utc', '')

                # Новый день — сбрасываем алерты
                if current_date != last_date:
                    alerted.clear()
                    last_date = current_date

                for kid, ki in data.get('keys', {}).items():
                    for mod, s in ki.get('models', {}).items():
                        tag = f"{kid}_{mod}"
                        # Алерт < 30% → через Important бот (со звуком)
                        if s['used'] > 0 and 0 < s['rem'] <= (s['limit'] * QUOTA_ALERT_PERCENT) and tag not in alerted:
                            msg = f"❗ <b>Квота {mod.upper()}</b> на {ki['name']}: {s['rem']}/{s['limit']} ({int(s['rem']/s['limit']*100)}%)"
                            send_important_alert(msg)
                            alerted.add(tag)
        except: pass
        await asyncio.sleep(QUOTA_CHECK_INTERVAL)

async def background_pubsub_alerts(app: Application):
    """Прослушивание алертов от воркеров через Pub/Sub"""
    if not _subscriber:
        logger.warning("Pub/Sub subscriber не инициализирован, алерты отключены.")
        return

    subscription_path = _subscriber.subscription_path(PROJECT_ID, PUBSUB_SUBSCRIPTION_ALERTS)

    def callback(message):
        try:
            data = json.loads(message.data.decode("utf-8"))
            sender = data.get("from", "Системы")
            alert_text = data.get("message", "Новое уведомление")

            text = f"🚨 УВЕДОМЛЕНИЕ от {sender}:\n{alert_text}"
            # Используем asyncio для отправки из sync callback
            asyncio.run_coroutine_threadsafe(
                app.bot.send_message(chat_id=LABS_CHAT_ID, text=text),
                asyncio.get_event_loop()
            )
            message.ack()
        except Exception as e:
            logger.error(f"Ошибка парсинга Pub/Sub alert: {e}")
            message.ack()

    try:
        _subscriber.subscribe(subscription_path, callback=callback)
        logger.info(f"🎧 Подписка на алерты ({PUBSUB_SUBSCRIPTION_ALERTS}) активирована.")
    except Exception as e:
        logger.warning(f"Не удалось подписаться на алерты: {e}")

# ──────────── Запуск ────────────

async def post_init(app: Application):
    """Вызывается после инициализации бота"""
    await app.bot.send_message(
        chat_id=LABS_CHAT_ID,
        text=(
            f"✅ <b>VAllround Orchestrator v3 запущен!</b>\n"
            f"🕒 {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
            f"🖥 {os.uname().nodename if hasattr(os, 'uname') else os.getenv('COMPUTERNAME', '?')}\n"
            f"🔑 Ключ: KEY_3 | Important: {'✅' if IMPORTANT_BOT_TOKEN else '❌'}"
        ),
        parse_mode="HTML"
    )
    # Запускаем фоновые задачи
    asyncio.create_task(quota_monitor(app))
    asyncio.create_task(background_pubsub_alerts(app))

def main():
    logger.info("=" * 60)
    logger.info("🤖 VAllround Orchestrator v3 Starting...")
    logger.info(f"   Labs Token: ...{BOT_TOKEN[-6:] if BOT_TOKEN else 'N/A'}")
    logger.info(f"   Important Token: ...{IMPORTANT_BOT_TOKEN[-6:] if IMPORTANT_BOT_TOKEN else 'N/A'}")
    logger.info(f"   Gemini Key: KEY_3")
    logger.info("=" * 60)

    # Инициализация Pub/Sub (не фатально если недоступен)
    _init_pubsub()

    # Строим приложение
    app = Application.builder().token(BOT_TOKEN).post_init(post_init).build()

    # Регистрация команд
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("ping", cmd_ping))
    app.add_handler(CommandHandler("quotas", cmd_quotas))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(CommandHandler("ask", cmd_ask))
    app.add_handler(CommandHandler("clear_buffer", cmd_clear_buffer))
    app.add_handler(CommandHandler("name", cmd_set_name_choice))
    app.add_handler(CommandHandler("cmd", cmd_exec))

    # Текстовые сообщения (кнопки, мысли, маршрутизация)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))

    logger.info("🚀 Бот запущен. Ожидание сообщений...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()
