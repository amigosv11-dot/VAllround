import logging
import asyncio
from telegram import Update, ReplyKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes
from src.config.settings import TELEGRAM
from src.core.vpn_mesh import get_mesh_status_text
from src.orchestrator.daemon import ParserDaemon, send_to_telegram

logging.basicConfig(format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO)
logger = logging.getLogger(__name__)

KEYBOARD = [
    ["📊 Квоты", "📋 Статус"],
    ["🔒 VPN Mesh", "🖥 ВМ"],
    ["🟢 Запуск парсинга", "🔴 Стоп"],
    ["🌐 Дашборд"]
]

parser_daemon = None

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
    if parser_daemon:
        await parser_daemon.start()
        await update.message.reply_text("🟢 Парсинг запущен.")

async def stop_parsing(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if parser_daemon:
        await parser_daemon.stop()
        await update.message.reply_text("🔴 Парсинг остановлен.")

async def post_init(application: Application):
    global parser_daemon
    chat_id = TELEGRAM.get("chat_id")
    if not chat_id:
        logger.warning("TELEGRAM_CHAT_ID не задан. Бот запущен, но даемон не сможет отправлять сообщения.")

    async def _daemon_callback(url, text):
        if chat_id:
            await send_to_telegram(application.bot, chat_id, url, text)

    parser_daemon = ParserDaemon(callback=_daemon_callback)
    await parser_daemon.start()

    if chat_id:
        try:
             await application.bot.send_message(chat_id=chat_id, text="🚀 Оркестратор запущен. Даемон парсинга автостартовал.")
        except Exception as e:
             logger.error(f"Failed to send start message: {e}")

async def post_stop(application: Application):
    global parser_daemon
    if parser_daemon:
        await parser_daemon.stop()

def main():
    token = TELEGRAM.get("important_token")
    if not token:
        print("Токен не задан!")
        return

    application = Application.builder().token(token).post_init(post_init).post_stop(post_stop).build()

    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("mesh", mesh_status))
    application.add_handler(CommandHandler("web", web_link))

    # regex should match exact buttons without raw string
    application.add_handler(MessageHandler(filters.Regex("^\U0001f7e2 \u0417\u0430\u043f\u0443\u0441\u043a \u043f\u0430\u0440\u0441\u0438\u043d\u0433\u0430$"), start_parsing))
    application.add_handler(MessageHandler(filters.Regex("^\U0001f534 \u0421\u0442\u043e\u043f$"), stop_parsing))

    application.run_polling()

if __name__ == "__main__":
    main()
