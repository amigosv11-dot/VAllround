import logging
from telegram import Update, ReplyKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes
from src.config.settings import TELEGRAM
from src.core.vpn_mesh import get_mesh_status_text
from src.orchestrator.parser_daemon import ParserDaemon

logging.basicConfig(format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO)

daemon = ParserDaemon()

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

async def start_parsing(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if daemon.is_running:
        await update.message.reply_text("Парсинг уже запущен. Выполняю немедленный запрос для вас...")
    else:
        await daemon.start()
        await update.message.reply_text("🟢 Парсинг запущен. Собираю данные...")

    # Trigger one-off extraction and reply immediately
    await update.message.reply_text("⏳ Добываю качественные фото из Бангладеш и описываю окружение...")
    result = await daemon.fetch_and_describe()

    if result.get("photos"):
        for photo_url in result["photos"]:
            try:
                await update.message.reply_photo(photo=photo_url)
            except Exception as e:
                logging.error(f"Не удалось отправить фото: {e}")

    if result.get("description"):
        # Remove parse_mode to prevent BadRequest crashes from raw LLM output containing unescaped markdown characters.
        await update.message.reply_text(f"📝 Описание сцены:\n\n{result['description']}")
    else:
        await update.message.reply_text("Не удалось получить описание.")

async def stop_parsing(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not daemon.is_running:
        await update.message.reply_text("Парсинг не запущен.")
    else:
        await daemon.stop()
        await update.message.reply_text("🔴 Парсинг остановлен.")

async def post_init(application: Application):
    # Start the daemon automatically
    await daemon.start()

def main():
    token = TELEGRAM["important_token"]
    if not token:
        print("Токен не задан!")
        return
    application = Application.builder().token(token).post_init(post_init).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("mesh", mesh_status))
    application.add_handler(CommandHandler("web", web_link))
    application.add_handler(MessageHandler(filters.Regex("^🟢 Запуск парсинга$"), start_parsing))
    application.add_handler(MessageHandler(filters.Regex("^🔴 Стоп$"), stop_parsing))
    application.run_polling()

if __name__ == "__main__":
    main()
