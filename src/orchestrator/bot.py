import logging
from telegram import Update, ReplyKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes
from src.config.settings import TELEGRAM
from src.core.vpn_mesh import get_mesh_status_text
from src.orchestrator.parser_daemon import ParserDaemon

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

async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text
    daemon = context.bot_data.get("daemon")
    if not daemon:
        return

    if text == "🟢 Запуск парсинга":
        if daemon.start():
            await update.message.reply_text("Запускаю демона...")
        else:
            await update.message.reply_text("Демон уже запущен.")
    elif text == "🔴 Стоп":
        if daemon.stop():
            await update.message.reply_text("Останавливаю демона...")
        else:
            await update.message.reply_text("Демон уже остановлен.")
    else:
        await update.message.reply_text(f"Неизвестная команда: {text}")

async def post_init(application: Application):
    async def send_message_callback(text: str):
        # Omit parse_mode="Markdown" to prevent BadRequest on raw unescaped LLM outputs
        await application.bot.send_message(chat_id=TELEGRAM["chat_id"], text=text)

    daemon = ParserDaemon(send_message_callback)
    application.bot_data["daemon"] = daemon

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
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    application.run_polling()

if __name__ == "__main__":
    main()
