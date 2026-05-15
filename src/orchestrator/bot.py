import logging
from telegram import Update, ReplyKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes
from src.config.settings import TELEGRAM
from src.core.vpn_mesh import get_mesh_status_text
from src.orchestrator.daemon import ParserDaemon

logging.basicConfig(format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO)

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

async def web_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("🔗 Ваш дашборд доступен на ВМ3 (Шлюзе): http://10.66.66.3/")

async def start_parsing(update: Update, context: ContextTypes.DEFAULT_TYPE):
    daemon: ParserDaemon = context.application.bot_data.get("daemon")
    if daemon:
        if daemon.start():
            await update.message.reply_text("Запуск парсинга...")
        else:
            await update.message.reply_text("Парсинг уже запущен.")
    else:
        await update.message.reply_text("Ошибка: daemon не инициализирован.")

async def stop_parsing(update: Update, context: ContextTypes.DEFAULT_TYPE):
    daemon: ParserDaemon = context.application.bot_data.get("daemon")
    if daemon:
        if daemon.stop():
            await update.message.reply_text("Остановка парсинга...")
        else:
            await update.message.reply_text("Парсинг не был запущен.")
    else:
        await update.message.reply_text("Ошибка: daemon не инициализирован.")

async def post_init(application: Application):
    chat_id = TELEGRAM.get("chat_id")
    if not chat_id:
        logging.warning("TELEGRAM_CHAT_ID is not set! ParserDaemon will not be able to send messages.")

    async def send_msg(text):
        if chat_id:
            await application.bot.send_message(chat_id=chat_id, text=text, parse_mode="Markdown")

    daemon = ParserDaemon(send_message_callback=send_msg)
    application.bot_data["daemon"] = daemon
    daemon.start()

async def post_stop(application: Application):
    daemon: ParserDaemon = application.bot_data.get("daemon")
    if daemon:
        daemon.stop()

def main():
    token = TELEGRAM.get("important_token")
    if not token:
        print("Токен не задан!")
        return
    application = Application.builder().token(token).post_init(post_init).post_stop(post_stop).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("mesh", mesh_status))
    application.add_handler(CommandHandler("web", web_link))
    application.add_handler(MessageHandler(filters.Regex("^🟢 Запуск парсинга$"), start_parsing))
    application.add_handler(MessageHandler(filters.Regex("^🔴 Стоп$"), stop_parsing))
    application.run_polling()

if __name__ == "__main__":
    main()
