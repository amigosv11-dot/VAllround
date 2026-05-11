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

async def _send_chunked_message(bot, chat_id, text):
    """Sends a message, chunking it if it exceeds Telegram's 4096 character limit."""
    chunk_size = 4000
    for i in range(0, len(text), chunk_size):
        await bot.send_message(chat_id=chat_id, text=text[i:i + chunk_size], parse_mode="Markdown")

async def post_init(application: Application) -> None:
    chat_id = TELEGRAM.get("chat_id", 1478530512)

    async def daemon_callback(text):
        await _send_chunked_message(application.bot, chat_id, text)

    daemon = ParserDaemon(daemon_callback)
    application.bot_data["daemon"] = daemon
    daemon.start()

async def post_stop(application: Application) -> None:
    daemon = application.bot_data.get("daemon")
    if daemon:
        daemon.stop()

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    reply_markup = ReplyKeyboardMarkup(KEYBOARD, resize_keyboard=True)
    await update.message.reply_text("Оркестратор v4! Выберите команду.", reply_markup=reply_markup)

async def start_parsing(update: Update, context: ContextTypes.DEFAULT_TYPE):
    daemon = context.bot_data.get("daemon")
    if daemon:
        daemon.start()
        await update.message.reply_text("🟢 Парсинг запущен.")

async def stop_parsing(update: Update, context: ContextTypes.DEFAULT_TYPE):
    daemon = context.bot_data.get("daemon")
    if daemon:
        daemon.stop()
        await update.message.reply_text("🔴 Парсинг остановлен.")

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
    application.add_handler(MessageHandler(filters.Regex("^🟢 Запуск парсинга$"), start_parsing))
    application.add_handler(MessageHandler(filters.Regex("^🔴 Стоп$"), stop_parsing))
    application.run_polling()

if __name__ == "__main__":
    main()
