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

daemon: ParserDaemon = None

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
    global daemon
    if daemon:
        daemon.start()
        await update.message.reply_text("Команда запуска парсинга отправлена.")
    else:
        await update.message.reply_text("Ошибка: Даемон не инициализирован.")

async def stop_parsing(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global daemon
    if daemon:
        await daemon.stop()
        await update.message.reply_text("Команда остановки парсинга отправлена.")
    else:
        await update.message.reply_text("Ошибка: Даемон не инициализирован.")

async def post_init(application: Application):
    global daemon
    chat_id = TELEGRAM.get("chat_id")

    async def send_to_telegram(text: str):
        if chat_id:
            await application.bot.send_message(chat_id=chat_id, text=text, parse_mode="Markdown")

    daemon = ParserDaemon(send_message_callback=send_to_telegram)
    daemon.start()
    logging.info("[Bot] ParserDaemon initialized and started via post_init.")

async def post_stop(application: Application):
    global daemon
    if daemon:
        await daemon.stop()
        logging.info("[Bot] ParserDaemon stopped via post_stop.")

def main():
    token = TELEGRAM["important_token"]
    if not token:
        print("Токен не задан!")
        return
    application = Application.builder().token(token).post_init(post_init).post_stop(post_stop).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("mesh", mesh_status))
    application.add_handler(CommandHandler("web", web_link))

    application.add_handler(MessageHandler(filters.Regex(r"^\U0001f7e2 Запуск парсинга$"), start_parsing))
    application.add_handler(MessageHandler(filters.Regex(r"^\U0001f534 Стоп$"), stop_parsing))

    application.run_polling()

if __name__ == "__main__":
    main()
