import logging
import asyncio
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

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    reply_markup = ReplyKeyboardMarkup(KEYBOARD, resize_keyboard=True)
    await update.message.reply_text("Оркестратор v4! Выберите команду.", reply_markup=reply_markup)

async def mesh_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("⏳ Проверяю WireGuard VPN...")
    status_text = await get_mesh_status_text()
    await update.message.reply_text(status_text, parse_mode="Markdown")

async def web_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("🔗 Ваш дашборд доступен на ВМ3 (Шлюзе): http://10.66.66.3/")


# Daemon instance
parser_daemon = None


# Keep a single bot instance to prevent resource leaks
_tg_bot = None

async def send_to_chat(text: str):
    global _tg_bot
    try:
        if _tg_bot is None:
            from telegram import Bot
            _tg_bot = Bot(token=TELEGRAM["important_token"])
        chat_id = TELEGRAM.get("chat_id")
        if chat_id:
            await _tg_bot.send_message(chat_id=chat_id, text=text)
    except Exception as e:
        logging.error(f"Failed to send message: {e}")


async def start_parsing(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if parser_daemon:
        await parser_daemon.start()
        await update.message.reply_text("Запуск парсинга начат.")

async def stop_parsing(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if parser_daemon:
        await parser_daemon.stop()
        await update.message.reply_text("Парсинг остановлен.")

async def post_init(application: Application):
    global parser_daemon
    parser_daemon = ParserDaemon(output_callback=send_to_chat)
    await parser_daemon.start()

async def post_stop(application: Application):
    if parser_daemon:
        await parser_daemon.stop()

def main():
    token = TELEGRAM.get("important_token")
    if not token:
        print("Токен не задан!")
        return

    chat_id = TELEGRAM.get("chat_id")
    if not chat_id:
        logging.warning("TELEGRAM['chat_id'] is not set, but continuing anyway.")

    application = Application.builder().token(token).post_init(post_init).post_stop(post_stop).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("mesh", mesh_status))
    application.add_handler(CommandHandler("web", web_link))
    application.add_handler(MessageHandler(filters.Regex("^🟢 Запуск парсинга$"), start_parsing))
    application.add_handler(MessageHandler(filters.Regex("^🔴 Стоп$"), stop_parsing))
    application.run_polling()

if __name__ == "__main__":
    main()
