import os
import glob
import asyncio
import google.generativeai as genai
from pathlib import Path
from dotenv import load_dotenv

# Настройки пути к папке Data
DATA_DIR = Path(r"C:\Users\Владимир\Desktop\VAllround\Data")
OUTPUT_EXT = ".flash.txt" # Расширение для сохраненных результатов
MODEL_NAME = "gemini-2.0-flash" # Та самая "флешка"

# Ваш пул ключей с триал кредитами по $5
API_KEYS = [
    os.getenv("GEMINI_KEY_1"),
    os.getenv("GEMINI_KEY_2"),
    # Сюда можно подтянуть ваш QuotaManager для динамических ключей
]

# Системный промпт (инструкция)
SYSTEM_PROMPT = """Вы - AI-ассистент для обработки текстовых слоев и документов. 
Пожалуйста, извлеките или проанализируйте переданный текст."""

async def process_file(file_path: Path, model: genai.GenerativeModel, semaphore: asyncio.Semaphore):
    """Асинхронная обработка одного файла и сохранение результата рядом."""
    out_path = file_path.with_suffix(OUTPUT_EXT)
    
    # Если уже обработан - пропускаем
    if out_path.exists():
        return
    
    async with semaphore:
        try:
            content = file_path.read_text(encoding='utf-8', errors='ignore')
            if not content.strip():
                return
            
            # Асинхронный вызов модели
            response = await model.generate_content_async(
                contents=[content]
            )
            
            if response.text:
                out_path.write_text(response.text, encoding='utf-8')
                print(f"✅ Готово: {file_path.name}")
            else:
                print(f"⚠️ Пустой ответ: {file_path.name}")
                
        except Exception as e:
            print(f"❌ Ошибка {file_path.name}: {e}")
            # Здесь можно добавить логику смены ключа при 429 Resource Exhausted

async def main():
    load_dotenv()
    
    # 1. Собираем все текстовые файлы из Data (исходники)
    files_to_process = []
    for ext in ["*.txt", "*.md", "*.json"]:
        files_to_process.extend(DATA_DIR.rglob(ext))
        
    # Отфильтруем сами файлы-результаты, чтобы не обрабатывать их дважды
    files_to_process = [f for f in files_to_process if not f.name.endswith(OUTPUT_EXT)]
    
    if not files_to_process:
        print(f"📭 Папка {DATA_DIR} пуста или нет подходящих файлов.")
        return

    print(f"📂 Найдено файлов для батчинга: {len(files_to_process)}")
    print(f"🚀 Запуск через модель: {MODEL_NAME}")
    
    # Берем первый рабочий ключ (в идеале здесь интеграция с quota_bridge)
    active_key = API_KEYS[0] or os.getenv("GEMINI_API_KEY")
    if not active_key:
        print("❌ Не найден API ключ!")
        return
        
    genai.configure(api_key=active_key)
    model = genai.GenerativeModel(MODEL_NAME, system_instruction=SYSTEM_PROMPT)
    
    # Ограничиваем нагрузку, чтобы не словить 429 ошибку с ходу
    # Если ключ платный ($5 триал), лимиты высокие, но лучше держать 10-15 одновременных потоков.
    concurrency_limit = 10
    semaphore = asyncio.Semaphore(concurrency_limit)
    
    # 2. Формируем пул задач
    tasks = [process_file(f, model, semaphore) for f in files_to_process]
    
    # 3. Запускаем "батч"
    print("⏳ Ожидание завершения обработки...")
    await asyncio.gather(*tasks)
    print("🎉 Вся папка обработана. Результаты вернулись на свои места!")

if __name__ == "__main__":
    if not DATA_DIR.exists():
        DATA_DIR.mkdir(parents=True, exist_ok=True)
    asyncio.run(main())
