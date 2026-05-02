import logging
from telegram import Update, ReplyKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes
from src.config.settings import TELEGRAM
from src.core.vpn_mesh import get_mesh_status_text
from src.orchestrator.parser_daemon import ParserDaemon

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


async def start_parser(update: Update, context: ContextTypes.DEFAULT_TYPE):
    daemon = context.bot_data.get("daemon")
    if daemon:
        daemon.start()
        await update.message.reply_text("🟢 ParserDaemon started!")
    else:
        await update.message.reply_text("⚠️ ParserDaemon not initialized.")

async def stop_parser(update: Update, context: ContextTypes.DEFAULT_TYPE):
    daemon = context.bot_data.get("daemon")
    if daemon:
        await daemon.stop()
        await update.message.reply_text("🔴 ParserDaemon stopped!")
    else:
        await update.message.reply_text("⚠️ ParserDaemon not initialized.")

async def post_init(application: Application):
    chat_id = TELEGRAM.get("chat_id")
    if not chat_id:
        logging.warning("TELEGRAM_CHAT_ID not set! Daemon messages won't be sent.")

    async def send_message(text: str):
        if chat_id:
            await application.bot.send_message(chat_id=chat_id, text=text)

    daemon = ParserDaemon(send_message_callback=send_message)
    application.bot_data["daemon"] = daemon
    logging.info("ParserDaemon initialized in bot_data")

async def post_stop(application: Application):
    daemon = application.bot_data.get("daemon")
    if daemon:
        await daemon.stop()
        logging.info("ParserDaemon stopped during application shutdown")

def main():
    token = TELEGRAM["important_token"]
    if not token:
        print("Токен не задан!")
        return
    application = Application.builder().token(token).post_init(post_init).post_stop(post_stop).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("mesh", mesh_status))
    application.add_handler(CommandHandler("web", web_link))
    application.add_handler(MessageHandler(filters.Regex("^🟢 Запуск парсинга$"), start_parser))
    application.add_handler(MessageHandler(filters.Regex("^🔴 Стоп$"), stop_parser))
    application.run_polling()

if __name__ == "__main__":
    main()
