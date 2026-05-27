import logging
from telegram import Update, ReplyKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes
from src.config.settings import TELEGRAM
from src.core.vpn_mesh import get_mesh_status_text
from src.orchestrator.daemon import ParserDaemon

logging.basicConfig(format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO)

daemon = None

KEYBOARD = [
    ["📊 Квоты", "📋 Статус"],
    ["🔒 VPN Mesh", "🖥 ВМ"],
    ["🟢 Запуск парсинга", "🔴 Стоп"],
    ["🌐 Дашборд"]
]

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    reply_markup = ReplyKeyboardMarkup(KEYBOARD, resize_keyboard=True)
    await update.message.reply_text("Оркестратор v4! Выберите команду.", reply_markup=reply_markup)

async def mesh_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("⏳ Проверяю WireGuard VPN...")
    status_text = await get_mesh_status_text()
    await update.message.reply_text(status_text, parse_mode="Markdown")

async def start_daemon(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if daemon:
        daemon.start()
        await update.message.reply_text("✅ Парсинг Бангладеш запущен (ParserDaemon).")
    else:
        await update.message.reply_text("❌ Ошибка: Daemon не инициализирован.")

async def stop_daemon(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if daemon:
        daemon.stop()
        await update.message.reply_text("🛑 Парсинг остановлен.")
    else:
        await update.message.reply_text("❌ Ошибка: Daemon не инициализирован.")

async def web_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("🔗 Ваш дашборд доступен на ВМ3 (Шлюзе): http://10.66.66.3/")

async def post_init(application: Application):
    global daemon

    async def _send_to_telegram(text: str):
        chat_id = TELEGRAM.get("chat_id")
        if chat_id:
            try:
                await application.bot.send_message(chat_id=chat_id, text=text, parse_mode="Markdown")
            except Exception as e:
                logging.error(f"[Bot] Ошибка отправки сообщения: {e}")
        else:
            logging.warning("[Bot] TELEGRAM chat_id не задан. Сообщение не отправлено.")

    daemon = ParserDaemon(send_message_callback=_send_to_telegram)

    chat_id = TELEGRAM.get("chat_id")
    if chat_id:
        try:
            await application.bot.send_message(chat_id=chat_id, text="🚀 Бот стартовал, запускаем ParserDaemon...")
            daemon.start()
        except Exception as e:
            logging.error(f"[Bot] Не удалось отправить стартовое сообщение: {e}")
    else:
        logging.warning("[Bot] chat_id отсутствует, авто-старт демона и уведомление пропущены (или можно запустить через post_init, но без уведомления).")
        # Запустим демона в любом случае, просто не уведомляя в тг.
        daemon.start()

async def post_stop(application: Application):
    global daemon
    if daemon:
        daemon.stop()

def main():
    token = TELEGRAM["important_token"]
    if not token:
        print("Токен не задан!")
        return
    application = Application.builder().token(token).post_init(post_init).post_stop(post_stop).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("mesh", mesh_status))
    application.add_handler(CommandHandler("web", web_link))
    application.add_handler(MessageHandler(filters.Regex("^\U0001f7e2 \u0417\u0430\u043f\u0443\u0441\u043a \u043f\u0430\u0440\u0441\u0438\u043d\u0433\u0430$"), start_daemon))
    application.add_handler(MessageHandler(filters.Regex("^\U0001f534 \u0421\u0442\u043e\u043f$"), stop_daemon))
    application.run_polling()

if __name__ == "__main__":
    main()
