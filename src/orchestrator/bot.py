import logging
from telegram import Update, ReplyKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes
from src.config.settings import TELEGRAM
from src.core.vpn_mesh import get_mesh_status_text
from src.orchestrator.daemon import ParserDaemon

logging.basicConfig(format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO)

parser_daemon = None

async def send_telegram_msg(application: Application, text: str):
    chat_id = TELEGRAM.get("chat_id")
    if chat_id:
        try:
            await application.bot.send_message(chat_id=chat_id, text=text, parse_mode="Markdown", disable_web_page_preview=True)
        except Exception as e:
            logging.error(f"Failed to send telegram message: {e}")
    else:
        logging.warning("TELEGRAM['chat_id'] is not set, cannot send message.")

async def post_init(application: Application):
    global parser_daemon
    if not TELEGRAM.get("chat_id"):
        logging.warning("TELEGRAM['chat_id'] is missing, daemon messages will not be sent.")

    def _msg_callback(text):
        return send_telegram_msg(application, text)

    parser_daemon = ParserDaemon(send_message_callback=_msg_callback)
    parser_daemon.start()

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

async def manual_start_parsing(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global parser_daemon
    if parser_daemon:
        parser_daemon.start()
        await update.message.reply_text("Команда на запуск парсинга отправлена.")
    else:
        await update.message.reply_text("Ошибка: Демон не инициализирован.")

async def manual_stop_parsing(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global parser_daemon
    if parser_daemon:
        await parser_daemon.stop()
        await update.message.reply_text("Команда на остановку парсинга отправлена.")
    else:
        await update.message.reply_text("Ошибка: Демон не инициализирован.")

def main():
    token = TELEGRAM["important_token"]
    if not token:
        print("Токен не задан!")
        return
    application = Application.builder().token(token).post_init(post_init).post_stop(post_stop).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("mesh", mesh_status))
    application.add_handler(CommandHandler("web", web_link))

    application.add_handler(MessageHandler(filters.Regex("^\U0001f7e2 \u0417\u0430\u043f\u0443\u0441\u043a \u043f\u0430\u0440\u0441\u0438\u043d\u0433\u0430$"), manual_start_parsing))
    application.add_handler(MessageHandler(filters.Regex("^\U0001f534 \u0421\u0442\u043e\u043f$"), manual_stop_parsing))

    application.run_polling()

if __name__ == "__main__":
    main()
