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

parser_daemon = None

async def send_to_tg(text, photo_url=None, app=None):
    if not app:
        return
    chat_id = TELEGRAM.get("chat_id")
    if not chat_id:
        logging.warning("Telegram chat_id is missing, skipping sending message.")
        return
    try:
        if photo_url:
            await app.bot.send_photo(chat_id=chat_id, photo=photo_url, caption=text[:1024], parse_mode="Markdown")
        else:
            await app.bot.send_message(chat_id=chat_id, text=text, parse_mode="Markdown")
    except Exception as e:
        logging.error(f"Error sending message with Markdown: {e}")
        try:
            if photo_url:
                await app.bot.send_photo(chat_id=chat_id, photo=photo_url, caption=text[:1024])
            else:
                await app.bot.send_message(chat_id=chat_id, text=text)
        except Exception as inner_e:
            logging.error(f"Error sending plain text message fallback: {inner_e}")

async def start_parsing(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global parser_daemon
    if parser_daemon and parser_daemon._task:
        await update.message.reply_text("Парсинг уже запущен.")
    elif parser_daemon:
        await parser_daemon.start()
        await update.message.reply_text("Запуск парсинга...")
    else:
        await update.message.reply_text("Daemon not initialized.")

async def stop_parsing(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global parser_daemon
    if parser_daemon and parser_daemon._task:
        await parser_daemon.stop()
        await update.message.reply_text("Остановка парсинга...")
    else:
        await update.message.reply_text("Парсинг не запущен.")

async def post_init(application: Application):
    global parser_daemon
    async def _callback(text, photo_url=None):
        await send_to_tg(text, photo_url, app=application)
    parser_daemon = ParserDaemon(send_tg_callback=_callback)
    await parser_daemon.start()

async def post_stop(application: Application):
    global parser_daemon
    if parser_daemon:
        await parser_daemon.stop()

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

    application.add_handler(MessageHandler(filters.Regex("^\U0001f7e2 \u0417\u0430\u043f\u0443\u0441\u043a \u043f\u0430\u0440\u0441\u0438\u043d\u0433\u0430$"), start_parsing))
    application.add_handler(MessageHandler(filters.Regex("^\U0001f534 \u0421\u0442\u043e\u043f$"), stop_parsing))

    application.run_polling()

if __name__ == "__main__":
    main()
