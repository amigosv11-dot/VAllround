import os
import math
from pathlib import Path

# --- Настройки ---
# Цена за 1 миллион токенов (Input) для Gemini 1.5 Flash / Gemini 2.0 Flash
# Обычная цена: ~$0.075 за 1M. Цена в Batch API (скидка 50%): ~$0.0375 за 1M.
BATCH_IN_PRICE_PER_1M = 0.0375 

# Токены
TOKENS_PER_IMAGE = 258  # 1 картинка в Gemini = фиксированно 258 токенов
BYTES_PER_TEXT_TOKEN = 4 # В среднем 4 символа/байта на 1 текстовый токен

def estimate_project_tokens(project_dir: str):
    """
    Сканирует директорию проекта и выдает примерную стоимость 
    в Batch API для Gemini Flash.
    """
    path = Path(project_dir)
    if not path.exists():
        print(f"❌ Папка {project_dir} не найдена.")
        return

    total_images = 0
    total_text_bytes = 0
    total_pdfs = 0

    # Сканируем все файлы рекурсивно
    for file_path in path.rglob("*"):
        if not file_path.is_file():
            continue
            
        ext = file_path.suffix.lower()
        
        # Чертежи как картинки (JPEG, PNG, WebP)
        if ext in ['.jpg', '.jpeg', '.png', '.webp', '.bmp']:
            total_images += 1
            
        # Текстовые данные
        elif ext in ['.txt', '.md', '.json', '.csv', '.xml']:
            total_text_bytes += file_path.stat().st_size
            
        # PDF (Обычно Gemini переводит каждую страницу в картинку 258 токенов)
        elif ext == '.pdf':
            total_pdfs += 1

    # Подсчет токенов
    image_tokens = total_images * TOKENS_PER_IMAGE
    text_tokens = total_text_bytes // BYTES_PER_TEXT_TOKEN
    
    # Для PDF грубо берем в среднем 5 страниц на документ (5 * 258). 
    # Вы можете поменять множитель, если ваши чертежи одностраничные.
    AVG_PAGES_PER_PDF = 2
    pdf_tokens = total_pdfs * AVG_PAGES_PER_PDF * TOKENS_PER_IMAGE

    total_tokens = image_tokens + text_tokens + pdf_tokens
    
    # Подсчет стоимости
    cost_usd = (total_tokens / 1_000_000) * BATCH_IN_PRICE_PER_1M

    print("="*50)
    print(f"📊 Анализ проекта: {project_dir}")
    print("="*50)
    print(f"🖼 Картинок (чертежей): {total_images} шт. (~{image_tokens:,} токенов)")
    print(f"📄 Текстов: {total_text_bytes / 1024:.1f} KB (~{text_tokens:,} токенов)")
    print(f"📑 PDF-файлов: {total_pdfs} шт. (~{pdf_tokens:,} токенов, взято по {AVG_PAGES_PER_PDF} стр.)")
    print("-" * 50)
    print(f"🧠 ИТОГО ТОКЕНОВ (Input): ~{total_tokens:,}")
    print(f"💰 Оценочная стоимость через Batch API (Flash 3/1.5): ${cost_usd:.6f}")
    if total_tokens > 0:
        print(f"💡 С $5 на балансе вы можете прогнать такую папку {math.floor(5.0 / cost_usd):,} раз!")
    print("="*50)

if __name__ == "__main__":
    # Укажите путь к папке с вашими проектами или чертежами:
    target_dir = r"C:\Users\Владимир\Desktop\VAllround\Data"
    estimate_project_tokens(target_dir)
