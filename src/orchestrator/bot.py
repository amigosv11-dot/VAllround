import logging
from telegram import Update, ReplyKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes
from src.config.settings import TELEGRAM
from src.core.vpn_mesh import get_mesh_status_text
from src.orchestrator.daemon import ParserDaemon

logging.basicConfig(format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO)
logger = logging.getLogger(__name__)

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

async def handle_start_parsing(update: Update, context: ContextTypes.DEFAULT_TYPE):
    daemon = context.application.bot_data.get("daemon")
    if daemon:
        if daemon.start():
            await update.message.reply_text("🟢 Парсинг запущен!")
        else:
            await update.message.reply_text("⚠️ Парсинг уже работает.")
    else:
        await update.message.reply_text("❌ Демон не инициализирован.")

async def handle_stop_parsing(update: Update, context: ContextTypes.DEFAULT_TYPE):
    daemon = context.application.bot_data.get("daemon")
    if daemon:
        if await daemon.stop():
            await update.message.reply_text("🔴 Парсинг остановлен.")
        else:
            await update.message.reply_text("⚠️ Парсинг уже остановлен.")
    else:
        await update.message.reply_text("❌ Демон не инициализирован.")

async def post_init(application: Application):
    logger.info("Initializing ParserDaemon...")
    chat_id = TELEGRAM.get("chat_id")

    async def send_message_callback(text: str):
        if chat_id:
            try:
                await application.bot.send_message(chat_id=chat_id, text=text, parse_mode="Markdown")
            except Exception as e:
                logger.error(f"Failed to send message via callback: {e}")

    daemon = ParserDaemon(send_message_callback=send_message_callback)
    application.bot_data["daemon"] = daemon
    daemon.start()

async def post_stop(application: Application):
    logger.info("Stopping ParserDaemon...")
    daemon = application.bot_data.get("daemon")
    if daemon:
        await daemon.stop()

def main():
    token = TELEGRAM["important_token"]
    if not token:
        print("Токен не задан!")
        return
    application = Application.builder().token(token).post_init(post_init).post_stop(post_stop).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("mesh", mesh_status))
    application.add_handler(CommandHandler("web", web_link))
    application.add_handler(MessageHandler(filters.Regex("^🟢 Запуск парсинга$"), handle_start_parsing))
    application.add_handler(MessageHandler(filters.Regex("^🔴 Стоп$"), handle_stop_parsing))
    application.run_polling()

if __name__ == "__main__":
    main()
