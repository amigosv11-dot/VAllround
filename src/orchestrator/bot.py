import logging
from telegram import Update, ReplyKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes
from src.config.settings import TELEGRAM
from src.core.vpn_mesh import get_mesh_status_text
from src.orchestrator.daemon import ParserDaemon

logging.basicConfig(format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO)

parser_daemon = None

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

async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global parser_daemon
    text = update.message.text
    if text == "🟢 Запуск парсинга":
        if parser_daemon:
            await parser_daemon.start()
            await update.message.reply_text("▶️ Парсинг запущен.")
        else:
            await update.message.reply_text("⚠️ Ошибка: демон не инициализирован.")
    elif text == "🔴 Стоп":
        if parser_daemon:
            await parser_daemon.stop()
            await update.message.reply_text("⏹ Парсинг остановлен.")
        else:
            await update.message.reply_text("⚠️ Ошибка: демон не инициализирован.")

async def post_init(application: Application):
    global parser_daemon
    chat_id = TELEGRAM.get("chat_id")
    if not chat_id:
        logging.warning("[BOT] TELEGRAM chat_id is not set. Messages will not be sent.")

    parser_daemon = ParserDaemon(application.bot, chat_id)
    await parser_daemon.start()
    logging.info("[BOT] Parser daemon initialized and started.")

async def post_stop(application: Application):
    global parser_daemon
    if parser_daemon:
        await parser_daemon.stop()
        logging.info("[BOT] Parser daemon stopped.")

def main():
    token = TELEGRAM.get("important_token")
    if not token:
        print("Токен не задан!")
        return
    application = Application.builder().token(token).post_init(post_init).post_stop(post_stop).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("mesh", mesh_status))
    application.add_handler(CommandHandler("web", web_link))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    application.run_polling()

if __name__ == "__main__":
    main()
