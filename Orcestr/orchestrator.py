#!/usr/bin/env python3
"""
VAllround Unified Telegram Orchestrator
========================================
Объединяет функции 3 ботов в один надёжный процесс:
  - telegram_bot.py     → Pub/Sub маршрутизация + алерты
  - telegram_manager.py → кнопки, квоты, буфер мыслей, /ask, /cmd
  - telegram_spammer.py → фоновый мониторинг квот

Развёртывание: systemd сервис на Linux VM (tg-bot-vm)
"""

import os
import sys
import json
import asyncio
import logging
import datetime
from pathlib import Path

from telegram import Update, ReplyKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes

# ──────────── Конфигурация ────────────

# Путь к .env: сначала ищем рядом с собой, потом в cloud/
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

# Токен бота и ID чата — берём из .env, если нет — из JSON-конфига
BOT_TOKEN = os.getenv("TELEGRAM_MANAGER_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

if not BOT_TOKEN and CONFIG_FILE.exists():
    with open(CONFIG_FILE) as f:
        cfg = json.load(f)
        BOT_TOKEN = cfg.get("token")
        CHAT_ID = CHAT_ID or str(cfg.get("chat_id"))

if not BOT_TOKEN or not CHAT_ID:
    print("❌ Не найдены TELEGRAM_MANAGER_TOKEN и TELEGRAM_CHAT_ID!")
    print("   Задайте их в .env или config/telegram_config.json")
    sys.exit(1)

CHAT_ID = int(CHAT_ID)

# GCP
PROJECT_ID = os.getenv("PROJECT_ID", "vallround")
PUBSUB_TOPIC_TASKS = "tasks-new"
PUBSUB_SUBSCRIPTION_ALERTS = "alerts-sub"

# Мониторинг квот
QUOTA_CHECK_INTERVAL = 300  # секунд (5 мин)
QUOTA_ALERT_THRESHOLD = 50  # RPD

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

def get_quota_manager():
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
LAST_AGENT = "всем"

# ──────────── Проверка доступа ────────────

async def check_access(update: Update) -> bool:
    if update.effective_chat.id != CHAT_ID:
        await update.message.reply_text("🚫 Доступ запрещен.")
        return False
    return True

# ──────────── Команды ────────────

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await check_access(update): return
    await update.message.reply_text(
        "🤖 VAllround Orchestrator на связи!\n\n"
        "Команды:\n"
        "📊 Квоты — статистика API\n"
        "мысль/запиши/запомни — в буфер\n"
        "/ask — отправить буфер в Gemini Pro\n"
        "opus, задача — маршрутизация в Pub/Sub\n"
        "/cmd ls -la — выполнить shell\n"
        "/ping — проверка связи",
        reply_markup=KEYBOARD
    )

async def cmd_ping(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await check_access(update): return
    pubsub_ok = "✅" if _publisher else "❌"
    qm = get_quota_manager()
    firestore_ok = "✅" if (qm and qm.db) else "❌ (local mode)"
    await update.message.reply_text(
        f"🏓 Понг!\n"
        f"   Pub/Sub: {pubsub_ok}\n"
        f"   Firestore: {firestore_ok}\n"
        f"   VM: {os.uname().nodename if hasattr(os, 'uname') else os.getenv('COMPUTERNAME', '?')}",
        reply_markup=KEYBOARD
    )

async def cmd_quotas(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await check_access(update): return
    try:
        qm = get_quota_manager()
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
        f"💬 Последний агент: {LAST_AGENT}",
        reply_markup=KEYBOARD
    )

async def cmd_ask(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Отправляет накопленный буфер мыслей в Gemini Pro"""
    if not await check_access(update): return
    global user_thoughts_buffer

    if not user_thoughts_buffer:
        await update.message.reply_text("📭 Буфер мыслей пуст. Начните с 'мысль ...' или 'запиши ...'")
        return

    qm = get_quota_manager()
    best_key = "key3_res"
    api_key = None

    if qm:
        try:
            best_key, rem = qm.get_best_key("pro", "key2_pc")
            if rem <= 0:
                await update.message.reply_text("❌ Лимит PRO исчерпан на всех ключах.")
                return
        except Exception as e:
            logger.warning(f"get_best_key error: {e}")

    # Определяем физический токен
    env_map = {"key1_laptop": "GEMINI_API_KEY", "key2_pc": "GEMINI_API_KEY_2", "key3_res": "GEMINI_API_KEY_3"}
    api_key = os.getenv(env_map.get(best_key, "GEMINI_API_KEY_3"))

    if not api_key:
        await update.message.reply_text(f"❌ API ключ не найден для {best_key}")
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

    await update.message.reply_text(f"🤔 Думаю... (ключ: {best_key})")

    try:
        from google import genai
        client = genai.Client(api_key=api_key)

        loop = asyncio.get_running_loop()
        response = await loop.run_in_executor(
            None,
            lambda: client.models.generate_content(model='gemini-2.5-pro', contents=full_prompt)
        )
        answer = response.text

        # Токены
        used_tokens = 0
        if response.usage_metadata:
            used_tokens = getattr(response.usage_metadata, 'total_token_count', 0)

        if qm:
            qm.consume(best_key, "pro", tokens=used_tokens, script_name="orchestrator")

        # Отправка (разбивка по 4000 символов)
        for i in range(0, len(answer), 4000):
            await update.message.reply_text(answer[i:i+4000])

        user_thoughts_buffer.clear()
        await update.message.reply_text(f"🧹 Буфер очищен. Токенов: {used_tokens}")

    except Exception as e:
        await update.message.reply_text(f"❌ Ошибка Gemini: {e}")

async def cmd_clear_buffer(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await check_access(update): return
    global user_thoughts_buffer
    user_thoughts_buffer.clear()
    await update.message.reply_text("🧹 Буфер мыслей очищен.", reply_markup=KEYBOARD)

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

    # 3. Маршрутизация задач агентам через Pub/Sub 
    # Формат: "opus, сделай то-то" или просто текст (→ последнему агенту)
    if _publisher:
        parts = text.split(maxsplit=1)
        if len(parts) > 1 and (parts[0].endswith(',') or len(parts[0]) <= 10):
            agent = parts[0].strip(' ,.:').lower()
            task_text = parts[1].strip()
            LAST_AGENT = agent
        else:
            agent = LAST_AGENT
            task_text = text

        await update.message.reply_text(f"⏳ Передаю агенту '{agent}' в облако...")
        if publish_task(agent, task_text):
            await update.message.reply_text(f"✅ Задача передана в Переговорную (tasks-new).", reply_markup=KEYBOARD)
        else:
            await update.message.reply_text(f"❌ Ошибка Pub/Sub. Проверьте логи.", reply_markup=KEYBOARD)
    else:
        await update.message.reply_text(
            "Неизвестная команда. Доступные:\n"
            "• Кнопки клавиатуры\n"
            "• мысль/запиши → буфер\n"
            "• /ask → Gemini Pro\n"
            "• /cmd → shell\n"
            "• /ping → проверка",
            reply_markup=KEYBOARD
        )

# ──────────── Фоновые задачи ────────────

async def background_quota_monitor(app: Application):
    """Мониторинг квот каждые 5 минут (из telegram_spammer.py)"""
    alerted = set()
    last_date = ""

    await asyncio.sleep(10)  # Даём боту время на запуск
    logger.info("🚨 Фоновый мониторинг квот запущен.")

    while True:
        try:
            qm = get_quota_manager()
            if qm:
                data = qm.get_stats()
                current_date = data.get('date_utc', '')

                # Новый день — сбрасываем алерты
                if current_date != last_date:
                    alerted.clear()
                    last_date = current_date

                for key_id, key_info in data.get('keys', {}).items():
                    for model, stats in key_info.get('models', {}).items():
                        tag = f"{key_id}_{model}"
                        rem = stats.get('rem', 0)
                        used = stats.get('used', 0)

                        if rem <= QUOTA_ALERT_THRESHOLD and rem > 0 and tag not in alerted:
                            msg = (
                                f"⚠️ <b>КВОТА заканчивается!</b>\n\n"
                                f"Ключ: {key_info.get('name', key_id)}\n"
                                f"Модель: {model.upper()}\n"
                                f"Осталось: {rem}"
                            )
                            await app.bot.send_message(chat_id=CHAT_ID, text=msg, parse_mode="HTML")
                            alerted.add(tag)

                        elif rem <= 0 and f"{tag}_empty" not in alerted and used > 0:
                            msg = (
                                f"🚨 <b>КВОТА ИСЧЕРПАНА!</b>\n\n"
                                f"Ключ: {key_info.get('name', key_id)}\n"
                                f"Модель: {model.upper()}\n"
                                f"Лимит {stats.get('limit', '?')} достигнут."
                            )
                            await app.bot.send_message(chat_id=CHAT_ID, text=msg, parse_mode="HTML")
                            alerted.add(f"{tag}_empty")

        except Exception as e:
            logger.error(f"Ошибка мониторинга квот: {e}")

        await asyncio.sleep(QUOTA_CHECK_INTERVAL)

async def background_pubsub_alerts(app: Application):
    """Прослушивание алертов от воркеров через Pub/Sub (из telegram_bot.py)"""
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
                app.bot.send_message(chat_id=CHAT_ID, text=text),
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
        chat_id=CHAT_ID,
        text=(
            f"✅ <b>VAllround Orchestrator запущен!</b>\n"
            f"🕒 {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
            f"🖥 {os.uname().nodename if hasattr(os, 'uname') else os.getenv('COMPUTERNAME', '?')}"
        ),
        parse_mode="HTML"
    )
    # Запускаем фоновые задачи
    asyncio.create_task(background_quota_monitor(app))
    asyncio.create_task(background_pubsub_alerts(app))

def main():
    logger.info("=" * 60)
    logger.info("🤖 VAllround Unified Orchestrator Starting...")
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
    app.add_handler(CommandHandler("cmd", cmd_exec))

    # Текстовые сообщения (кнопки, мысли, маршрутизация)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))

    logger.info("🚀 Бот запущен. Ожидание сообщений...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()
