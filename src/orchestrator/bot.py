import logging
from telegram import Update, ReplyKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes
from src.config.settings import TELEGRAM
from src.core.vpn_mesh import get_mesh_status_text
from src.orchestrator.daemon import ParserDaemon
import asyncio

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

async def handle_buttons(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text
    daemon: ParserDaemon = context.bot_data.get("daemon")

    if text == "🟢 Запуск парсинга":
        if daemon:
            daemon.start()
            await update.message.reply_text("Команда на запуск парсинга отправлена.")
        else:
            await update.message.reply_text("Ошибка: Демон не инициализирован.")

    elif text == "🔴 Стоп":
        if daemon:
            daemon.stop()
            await update.message.reply_text("Команда на остановку парсинга отправлена.")
        else:
            await update.message.reply_text("Ошибка: Демон не инициализирован.")

async def post_init(application: Application):
    def send_message(msg: str):
        # Fire-and-forget message sending
        asyncio.create_task(
            application.bot.send_message(chat_id=TELEGRAM["chat_id"], text=msg)
        )

    daemon = ParserDaemon(send_message_callback=send_message)
    application.bot_data["daemon"] = daemon
    daemon.start()  # Автоматический старт при запуске приложения

async def post_stop(application: Application):
    daemon = application.bot_data.get("daemon")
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
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_buttons))
    application.run_polling()

if __name__ == "__main__":
    main()
