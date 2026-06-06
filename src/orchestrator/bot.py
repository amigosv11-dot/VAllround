import logging
from telegram import Update, ReplyKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes
from src.config.settings import TELEGRAM
from src.core.vpn_mesh import get_mesh_status_text
from src.orchestrator.daemon import ParserDaemon

logging.basicConfig(format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO)

parser_daemon = None

async def send_daemon_message(application: Application, chat_id: int, text: str):
    try:
        await application.bot.send_message(chat_id=chat_id, text=text, parse_mode="Markdown")
    except Exception as e:
        logging.warning(f"Failed to send Markdown message, falling back to plain text. Error: {e}")
        try:
            await application.bot.send_message(chat_id=chat_id, text=text)
        except Exception as e2:
            logging.error(f"Failed to send plain text message: {e2}")

async def post_init(application: Application):
    global parser_daemon
    chat_id = TELEGRAM.get("chat_id")

    async def cb(text: str):
        if chat_id:
            await send_daemon_message(application, chat_id, text)
        else:
            logging.info(f"Daemon output (no chat_id): {text}")

    if not parser_daemon:
        parser_daemon = ParserDaemon(send_message_callback=cb)
        await parser_daemon.start()

async def post_stop(application: Application):
    global parser_daemon
    if parser_daemon:
        await parser_daemon.stop()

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
    global parser_daemon
    if parser_daemon and parser_daemon._task is None:
        await parser_daemon.start()
        await update.message.reply_text("🟢 Демон парсинга запущен.")
    else:
        await update.message.reply_text("ℹ️ Демон уже работает.")

async def stop_parsing(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global parser_daemon
    if parser_daemon and parser_daemon._task is not None:
        await parser_daemon.stop()
        # Message is sent inside the stop finally block via callback
    else:
        await update.message.reply_text("ℹ️ Демон не запущен.")

def main():
    token = TELEGRAM["important_token"]
    if not token:
        print("Токен не задан!")
        return
    application = Application.builder().token(token).post_init(post_init).post_stop(post_stop).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("mesh", mesh_status))
    application.add_handler(CommandHandler("web", web_link))

    # "🟢 Запуск парсинга"
    application.add_handler(MessageHandler(filters.Regex("^\U0001f7e2 \u0417\u0430\u043f\u0443\u0441\u043a \u043f\u0430\u0440\u0441\u0438\u043d\u0433\u0430$"), start_parsing))
    # "🔴 Стоп"
    application.add_handler(MessageHandler(filters.Regex("^\U0001f534 \u0421\u0442\u043e\u043f$"), stop_parsing))

    application.run_polling()

if __name__ == "__main__":
    main()
