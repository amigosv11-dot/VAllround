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

async def manual_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not parser_daemon:
        return
    if parser_daemon.is_running:
        await update.message.reply_text("⚠️ Парсер уже запущен.")
    else:
        await parser_daemon.start()
        await update.message.reply_text("✅ Парсер запущен.")

async def manual_stop(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not parser_daemon:
        return
    if not parser_daemon.is_running:
        await update.message.reply_text("⚠️ Парсер не запущен.")
    else:
        await parser_daemon.stop()
        await update.message.reply_text("⏹ Парсер остановлен.")

async def post_init(application: Application):
    global parser_daemon
    chat_id = TELEGRAM.get("chat_id")
    if not chat_id:
        logging.warning("TELEGRAM_CHAT_ID не задан. Парсер-демон не будет запущен.")
        return

    async def send_message_cb(text: str, parse_mode: str = None):
        await application.bot.send_message(chat_id=chat_id, text=text, parse_mode=parse_mode)

    async def send_photo_cb(photo: str):
        await application.bot.send_photo(chat_id=chat_id, photo=photo)

    parser_daemon = ParserDaemon(send_message_cb, send_photo_cb)
    await parser_daemon.start()

async def post_stop(application: Application):
    if parser_daemon:
        await parser_daemon.stop()

def main():
    token = TELEGRAM["important_token"]
    if not token:
        print("Токен не задан!")
        return
    application = Application.builder().token(token).post_init(post_init).post_stop(post_stop).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("mesh", mesh_status))
    application.add_handler(CommandHandler("web", web_link))
    application.add_handler(MessageHandler(filters.Regex("^\U0001f7e2 Запуск парсинга$"), manual_start))
    application.add_handler(MessageHandler(filters.Regex("^\U0001f534 Стоп$"), manual_stop))
    application.run_polling()

if __name__ == "__main__":
    main()
