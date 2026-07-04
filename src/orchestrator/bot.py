import logging
from telegram import Update, ReplyKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes
from src.config.settings import TELEGRAM
from src.core.vpn_mesh import get_mesh_status_text
from src.orchestrator.daemon import ParserDaemon

parser_daemon = None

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

async def cmd_start_parsing(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if parser_daemon and not parser_daemon.running:
        await parser_daemon.start()
        await update.message.reply_text("🟢 Парсинг запущен.")
    else:
        await update.message.reply_text("Парсинг уже работает.")

async def cmd_stop_parsing(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if parser_daemon and parser_daemon.running:
        await parser_daemon.stop()
        await update.message.reply_text("🔴 Парсинг остановлен.")
    else:
        await update.message.reply_text("Парсинг не запущен.")

async def post_init(application: Application):
    global parser_daemon

    async def _callback(image_url: str, report: str):
        chat_id = TELEGRAM.get("chat_id")
        if not chat_id:
            return

        try:
            await application.bot.send_photo(chat_id, photo=image_url)
        except Exception as e:
            logging.error(f"Error sending photo: {e}")

        # Chunking message to avoid 4096 limit
        chunk_size = 4000
        for i in range(0, len(report), chunk_size):
            chunk = report[i:i+chunk_size]
            try:
                await application.bot.send_message(chat_id, chunk, parse_mode="Markdown")
            except Exception:
                await application.bot.send_message(chat_id, chunk)

    parser_daemon = ParserDaemon(_callback)

    if TELEGRAM.get("chat_id"):
        await parser_daemon.start()
    else:
        logging.warning("TELEGRAM['chat_id'] is not set, parser_daemon initialized but needs manual start.")

async def post_stop(application: Application):
    global parser_daemon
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
    application.add_handler(MessageHandler(filters.Regex("^🟢 Запуск парсинга$"), cmd_start_parsing))
    application.add_handler(MessageHandler(filters.Regex("^🔴 Стоп$"), cmd_stop_parsing))
    application.run_polling()

if __name__ == "__main__":
    main()
