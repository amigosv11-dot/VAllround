import logging
from telegram import Update, ReplyKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes
from src.config.settings import TELEGRAM
from src.core.vpn_mesh import get_mesh_status_text
from src.orchestrator.daemon import ParserDaemon

parser_daemon = None

async def post_init(application: Application):
    global parser_daemon
    chat_id = TELEGRAM.get("chat_id")
    if chat_id:
        async def send_photo_cb(photo, **kwargs):
            await application.bot.send_photo(chat_id=chat_id, photo=photo, **kwargs)
        async def send_message_cb(text, **kwargs):
            await application.bot.send_message(chat_id=chat_id, text=text, **kwargs)

        parser_daemon = ParserDaemon(send_photo_cb, send_message_cb)
        parser_daemon.start()
        logging.info("ParserDaemon auto-started in post_init.")
    else:
        logging.warning("No chat_id configured, ParserDaemon not started.")

async def post_stop(application: Application):
    global parser_daemon
    if parser_daemon:
        parser_daemon.stop()
        logging.info("ParserDaemon stopped in post_stop.")

async def manual_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global parser_daemon
    if parser_daemon:
        parser_daemon.start()
        await update.message.reply_text("✅ Парсинг запущен.")
    else:
        await update.message.reply_text("❌ Демон не инициализирован (отсутствует chat_id).")

async def manual_stop(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global parser_daemon
    if parser_daemon:
        parser_daemon.stop()
        await update.message.reply_text("🛑 Парсинг остановлен.")
    else:
        await update.message.reply_text("❌ Демон не инициализирован.")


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

def main():
    token = TELEGRAM["important_token"]
    if not token:
        print("Токен не задан!")
        return
    application = Application.builder().token(token).post_init(post_init).post_stop(post_stop).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("mesh", mesh_status))
    application.add_handler(CommandHandler("web", web_link))
    application.add_handler(MessageHandler(filters.Regex("^🟢 Запуск парсинга$"), manual_start))
    application.add_handler(MessageHandler(filters.Regex("^🔴 Стоп$"), manual_stop))
    application.run_polling()

if __name__ == "__main__":
    main()
