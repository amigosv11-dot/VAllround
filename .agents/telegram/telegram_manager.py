import os
import sys
import json
import subprocess
from glob import glob
from telegram import Update, ReplyKeyboardMarkup, ReplyKeyboardRemove
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes
from dotenv import load_dotenv

import logging
logging.basicConfig(format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', level=logging.INFO)

# Load env vars
load_dotenv()
BOT_TOKEN = os.getenv("TELEGRAM_MANAGER_TOKEN")
ALLOWED_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

if not BOT_TOKEN or not ALLOWED_CHAT_ID:
    print("Установите TELEGRAM_MANAGER_TOKEN и TELEGRAM_CHAT_ID в .env файле.")
    sys.exit(1)

ALLOWED_CHAT_ID = int(ALLOWED_CHAT_ID)

# Клавиатура
reply_keyboard = [
    ["📊 Квоты", "📋 Статус очереди"],
    ["🟢 Запустить кластер", "🔴 Остановить кластер"]
]
markup = ReplyKeyboardMarkup(reply_keyboard, resize_keyboard=True)

async def check_access(update: Update) -> bool:
    if update.effective_chat.id != ALLOWED_CHAT_ID:
        await update.message.reply_text("Доступ запрещен.")
        return False
    return True

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await check_access(update): return
    await update.message.reply_text(
        "Привет! Я менеджер VAllround OCR Кластера 🤖\n\nВыбирай команду на клавиатуре:", 
        reply_markup=markup
    )

async def cmd_quotas(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await check_access(update): return
    
    try:
        # Пытаемся запустить quota_manager:
        result = subprocess.run(
            ["python", "cloud/quota_manager.py", "stats"], 
            capture_output=True, text=True, check=True
        )
        
        try:
            data = json.loads(result.stdout)
            msg = f"📅 Дата (UTC): {data.get('date_utc', 'N/A')}\n\n"
            for model, stats in data.get('models', {}).items():
                if stats['used_rpd'] > 0 or model.startswith("flash"):
                    msg += f"🔹 <b>{model}</b>\n"
                    msg += f"Использовано RPD: {stats['used_rpd']} / {stats['limit_rpd']}\n"
                    msg += f"Остаток RPD: {stats['remaining_rpd']}\n"
                    msg += f"Токены: {stats['used_tokens']:,}\n\n"
            
            await update.message.reply_html(msg, reply_markup=markup)
        except json.JSONDecodeError:
            await update.message.reply_text(f"Ошибка чтения JSON:\n{result.stdout[:500]}")
    except Exception as e:
        await update.message.reply_text(f"Ошибка проверки квот: {e}")

async def cmd_queue(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await check_access(update): return
    
    try:
        import sqlite3
        db_path = r"C:\Users\v.saltukov\Desktop\Parsing_KKS\New\parsing_v6.db"
        if os.path.exists(db_path):
            conn = sqlite3.connect(db_path)
            c = conn.cursor()
            c.execute("SELECT COUNT(*) FROM parsing_history WHERE status='SUCCESS'")
            success = c.fetchone()[0]
            c.execute("SELECT COUNT(*) FROM parsing_history WHERE ocr_pending=1")
            pending = c.fetchone()[0]
            conn.close()
            
            msg = f"📂 <b>Локальная БД (parsing_v6)</b>:\nУспешно обработано: {success}\nОжидает OCR-синхронизации: {pending}\n"
        else:
            msg = "Локальная БД не найдена.\n"
            
        await update.message.reply_html(msg, reply_markup=markup)
    except Exception as e:
        await update.message.reply_text(f"Ошибка проверки очереди: {e}")

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await check_access(update): return
    await update.message.reply_text("⚠ Функция запуска пока отключена для безопасности. Пожалуйста, запустите `start_parsing_cluster.bat` с рабочего стола.")

async def cmd_stop(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await check_access(update): return
    # В Windows убить определенные процессы может быть опасно, пока лучше ручками
    await update.message.reply_text("⚠ Функция остановки пока отключена. Пожалуйста, закройте окна CMD вручную на ПК.")

async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = update.message.text
    if text == "📊 Квоты":
        await cmd_quotas(update, context)
    elif text == "📋 Статус очереди":
        await cmd_queue(update, context)
    elif text == "🟢 Запустить кластер":
        await cmd_start(update, context)
    elif text == "🔴 Остановить кластер":
        await cmd_stop(update, context)
    elif text.startswith(("\\\\", "C:\\", "D:\\", "/")):
        # User is sending a path to push to the queue manually
        if not await check_access(update): return
        
        filepath = text.strip()
        filename = os.path.basename(filepath)
        
        try:
            from firestore_queue import TaskQueue
            from google.cloud import firestore
            import hashlib
            
            queue = TaskQueue()
            hasher = hashlib.md5(filepath.encode())
            file_hash = hasher.hexdigest()
            
            doc_ref = queue.db.collection(queue.collection_name).document(file_hash)
            doc_ref.set({
                "filepath": filepath,
                "filename": filename,
                "rpr_parent": "Manual_Telegram_Task",
                "doc_type": "PDF",
                "ocr_pending": 1,
                "status": "pending",
                "needs_vision": 0,
                "added_at": firestore.SERVER_TIMESTAMP
            })
            
            await update.message.reply_text(f"✅ Задача <b>{filename}</b> отправлена в очередь OCR воркерам!", parse_mode="HTML", reply_markup=markup)
        except Exception as e:
            await update.message.reply_text(f"❌ Ошибка добавления файла в очередь:\n{str(e)}", reply_markup=markup)
    else:
        await update.message.reply_text("Неизвестная команда или путь файла. Используйте клавиатуру или пришлите полный путь к файлу (начинающийся с \\\\ или C:\\).", reply_markup=markup)

def main() -> None:
    application = Application.builder().token(BOT_TOKEN).build()

    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("quotas", cmd_quotas))
    application.add_handler(CommandHandler("queue", cmd_queue))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))

    print("Менеджер Бот Запущен...")
    application.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()
