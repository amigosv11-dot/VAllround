import logging
from telegram import Update, ReplyKeyboardMarkup, InputMediaPhoto
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes
from src.config.settings import TELEGRAM
from src.core.vpn_mesh import get_mesh_status_text
from src.orchestrator.parser_daemon import daemon

logging.basicConfig(format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO)

KEYBOARD = [
    ["📊 Квоты", "📋 Статус"],
    ["🔒 VPN Mesh", "🖥 ВМ"],
    ["🟢 Запуск парсинга", "🔴 Стоп"],
    ["🌐 Дашборд"]
]

async def post_init(application: Application):
    await daemon.start()

async def post_stop(application: Application):
    await daemon.stop()

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    reply_markup = ReplyKeyboardMarkup(KEYBOARD, resize_keyboard=True)
    await update.message.reply_text("Оркестратор v4! Выберите команду.", reply_markup=reply_markup)

async def mesh_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("⏳ Проверяю WireGuard VPN...")
    status_text = await get_mesh_status_text()
    await update.message.reply_text(status_text, parse_mode="Markdown")

async def web_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("🔗 Ваш дашборд доступен на ВМ3 (Шлюзе): http://10.66.66.3/")

def split_message(text: str, chunk_size: int = 4000) -> list:
    return [text[i:i+chunk_size] for i in range(0, len(text), chunk_size)]

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text
    if text == "🟢 Запуск парсинга":
        await update.message.reply_text("⏳ Запускаю ручной цикл парсинга. Ищу фото Бангладеш...")
        data = await daemon.run_once()

        images = data.get("images", [])
        results = data.get("results", [])

        if images:
            try:
                media_group = [InputMediaPhoto(url) for url in images]
                await update.message.reply_media_group(media=media_group)
            except Exception as e:
                logging.error(f"Failed to send images: {e}")
                await update.message.reply_text("Не удалось загрузить изображения, но результаты готовы.")
        else:
            await update.message.reply_text("Изображения не найдены.")

        if not results:
            await update.message.reply_text("Ошибка: нет результатов от моделей.")
            return

        combined_text = "\n\n---\n\n".join(results)
        chunks = split_message(combined_text)

        for chunk in chunks:
            await update.message.reply_text(chunk) # No Markdown parse_mode to prevent escaping crashes

    elif text == "🔴 Стоп":
        await update.message.reply_text("🔴 Фоновый парсинг остановлен. Вы можете запустить его вручную.")
        await daemon.stop()
    else:
        pass # Ignore other messages for now

def main():
    token = TELEGRAM["important_token"]
    if not token:
        print("Токен не задан!")
        return
    application = Application.builder().token(token).post_init(post_init).post_stop(post_stop).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("mesh", mesh_status))
    application.add_handler(CommandHandler("web", web_link))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    application.run_polling()

if __name__ == "__main__":
    main()
