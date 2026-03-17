import os
import sys
import logging
from telegram import Update, ReplyKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes, CallbackQueryHandler
from dotenv import load_dotenv
from google.cloud import firestore as firestore_lib
from google import genai
from google.genai import types

# Синхронизация путей
sys.path.append(os.getcwd())
try:
    from quota_manager import QuotaManager
except ImportError:
    QuotaManager = None

logging.basicConfig(format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', level=logging.INFO)
load_dotenv()

# Настройка прокси (для обхода блокировок)
proxy_url = os.getenv("PROXY_URL")
if proxy_url:
    os.environ["HTTP_PROXY"] = proxy_url
    os.environ["HTTPS_PROXY"] = proxy_url
    print(f"🌐 Менеджер: используется прокси {proxy_url}")


db_cloud = firestore_lib.Client(project="vallround")
BOT_TOKEN = os.getenv("TELEGRAM_MANAGER_TOKEN")
ALLOWED_CHAT_ID = int(os.getenv("TELEGRAM_CHAT_ID", 0))

markup = ReplyKeyboardMarkup([
    ["📊 Квоты", "📋 Статус очереди"],
    ["🟢 Запустить кластер", "🔴 Остановить кластер"]
], resize_keyboard=True)

async def check_access(update: Update) -> bool:
    if not update.effective_chat: return False
    # Лог для определения ID чата (потом уберем)
    print(f"📩 Сообщение из чата ID: {update.effective_chat.id} ({update.effective_chat.type})")
    
    if update.effective_chat.id != ALLOWED_CHAT_ID:
        return False
    return True

async def cmd_quotas(update: Update):
    if not await check_access(update): return
    try:
        qm = QuotaManager()
        data = qm.get_stats()
        msg = f"🛰 <b>Облачная сводка (Firestore)</b>\nДата: {data['date_utc']}\nПотрачено: ${data['total_spent_usd']:.4f} / ${data['budget_limit_usd']}\n\n"
        for m, s in data["models"].items():
            if s['limit_rpd'] > 0:
                msg += f"🔹 {m}: <b>{s['remaining_rpd']}</b> / {s['limit_rpd']} (свободно)\n"
        await update.message.reply_html(msg, reply_markup=markup)
    except Exception as e:
        await update.message.reply_text(f"❌ Ошибка квот: {e}")

async def cmd_start_logic(update: Update):
    if not await check_access(update): return
    try:
        user = update.effective_user.username or "Unknown"
        # Записываем в базу
        db_cloud.collection("state").document("remote_control").set({
            "requested_start": True,
            "initiated_by": user,
            "timestamp": firestore_lib.SERVER_TIMESTAMP
        }, merge=True)
        await update.message.reply_text("🛰 СИГНАЛ ПРИНЯТ! Ноутбук должен подхватить его в течение 30 сек.")
    except Exception as e:
        await update.message.reply_text(f"❌ Ошибка базы (Firestore): {e}")

async def ask_gemini_pro(update: Update, text: str):
    try:
        api_key = os.getenv("GEMINI_API_KEY")
        qm = QuotaManager()
        model_id = "g3.1_pro"

        if not qm.can_process(model_id):
            await update.message.reply_text("❌ Лимит Gemini Pro исчерпан.")
            return

        # Отправляем "печатает..."
        await update.message.chat.send_action("typing")
        
        client = genai.Client(api_key=api_key)
        # Получаем краткий контекст из базы (опционально, но полезно)
        prompt = f"Ты помощник проекта VAllround. Отвечай кратко.\nВопрос: {text}"
        
        response = client.models.generate_content(
            model='gemini-1.5-pro',
            contents=prompt
        )
        
        answer = response.text
        tokens = response.usage_metadata.total_token_count if response.usage_metadata else 1000
        
        # Списываем квоту
        qm.consume(model_id, tokens=tokens)
        
        await update.message.reply_html(f"🧠 <b>PRO:</b>\n{answer}")
    except Exception as e:
        await update.message.reply_text(f"❌ Ошибка нейросети: {e}")

# Загружаем ID чатов
ALLOWED_CHAT_ID = int(os.getenv("TELEGRAM_CHAT_ID", 0))
IMPORTANT_CHAT_ID = int(os.getenv("IMPORTANT_CHAT_ID", 0))

async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.effective_chat: return
    chat_id = update.effective_chat.id
    text = update.message.text
    
    # Лог для отладки
    print(f"📩 Входящий чат: {chat_id} | Текст: {text[:20]}...")

    # 1. Личный чат (Менеджер): Только команды и кнопки
    if chat_id == ALLOWED_CHAT_ID:
        if text == "📊 Квоты": await cmd_quotas(update)
        elif text == "🟢 Запустить кластер": await cmd_start_logic(update)
        elif text == "работаем?": await update.message.reply_text("💪 Менеджер на связи.")
        # Нейросеть здесь МОЛЧИТ (как просили - тишина)
    
    # 2. Important чат: Только нейросеть (Gemini Pro)
    elif chat_id == IMPORTANT_CHAT_ID:
        await ask_gemini_pro(update, text)
    
    # 3. Все остальные чаты: Глухое молчание
    else:
        pass

def main():
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", lambda u,c: u.message.reply_text("VAllround Labs Online", reply_markup=markup)))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    print("Manager Ready...")
    app.run_polling()

if __name__ == "__main__":
    main()
