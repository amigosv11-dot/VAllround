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

async def parse_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    daemon: ParserDaemon = context.application.bot_data.get("daemon")
    if daemon:
        daemon.start()
        await update.message.reply_text("🟢 Парсер запущен.")
    else:
        await update.message.reply_text("❌ Ошибка: демон парсера не инициализирован.")

async def parse_stop(update: Update, context: ContextTypes.DEFAULT_TYPE):
    daemon: ParserDaemon = context.application.bot_data.get("daemon")
    if daemon:
        daemon.stop()
        await update.message.reply_text("🔴 Парсер остановлен.")
    else:
        await update.message.reply_text("❌ Ошибка: демон парсера не инициализирован.")

async def post_init(application: Application):
    daemon = ParserDaemon(send_message_cb=application.bot.send_message, chat_id=TELEGRAM["chat_id"])
    application.bot_data["daemon"] = daemon

async def post_stop(application: Application):
    daemon: ParserDaemon = application.bot_data.get("daemon")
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

    # Handlers for start/stop buttons
    application.add_handler(MessageHandler(filters.Regex("^🟢 Запуск парсинга$"), parse_start))
    application.add_handler(MessageHandler(filters.Regex("^🔴 Стоп$"), parse_stop))

    application.run_polling()

if __name__ == "__main__":
    main()
