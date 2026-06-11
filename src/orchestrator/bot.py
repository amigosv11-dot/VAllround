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

parser_daemon = None

async def start_daemon(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global parser_daemon
    if parser_daemon is None:
        async def send_report(report):
            try:
                await context.bot.send_message(chat_id=TELEGRAM.get("chat_id"), text=report, parse_mode="Markdown")
            except Exception as e:
                logging.error(f"Error sending message in markdown: {e}")
                try:
                    await context.bot.send_message(chat_id=TELEGRAM.get("chat_id"), text=report)
                except Exception as e:
                    logging.error(f"Error sending message: {e}")

        parser_daemon = ParserDaemon(callback=send_report)
    await parser_daemon.start()
    if update:
        await update.message.reply_text("✅ Парсинг запущен!")

async def stop_daemon(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global parser_daemon
    if parser_daemon is not None:
        await parser_daemon.stop()
    if update:
        await update.message.reply_text("🛑 Парсинг остановлен!")

async def post_init(application: Application):
    chat_id = TELEGRAM.get("chat_id")
    if chat_id:
        logging.info("Starting daemon in post_init...")
        global parser_daemon
        async def send_report(report):
            try:
                await application.bot.send_message(chat_id=chat_id, text=report, parse_mode="Markdown")
            except Exception as e:
                logging.error(f"Error sending message in markdown: {e}")
                try:
                    await application.bot.send_message(chat_id=chat_id, text=report)
                except Exception as e:
                    logging.error(f"Error sending message: {e}")

        parser_daemon = ParserDaemon(callback=send_report)
        await parser_daemon.start()
    else:
        logging.warning("No chat_id in TELEGRAM settings, skipping auto-start.")

async def post_stop(application: Application):
    global parser_daemon
    if parser_daemon is not None:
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
    application.add_handler(MessageHandler(filters.Regex("^🟢 Запуск парсинга$"), start_daemon))
    application.add_handler(MessageHandler(filters.Regex("^🔴 Стоп$"), stop_daemon))
    application.run_polling()

if __name__ == "__main__":
    main()
