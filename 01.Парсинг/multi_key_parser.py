#!/usr/bin/env python3
"""
multi_key_parser.py — Парсер архива с мульти-ключевой ротацией
==============================================================
Автор: Opus (Antigravity)
Дата: 2026-03-19

Функции:
  - Читает очередь файлов из SQLite (vallround_shared_memory.sqlite)
  - Для каждого файла: берёт свободный ключ → отправляет запрос → сохраняет результат
  - При ошибке ключа: помечает cooldown, берёт следующий
  - Прогресс — в лог и (опционально) в Telegram

Использование:
  python multi_key_parser.py                    # Запуск парсинга
  python multi_key_parser.py --dry-run --limit 5  # Тест без запросов
  python multi_key_parser.py --ping-only        # Только проверка ключей
  python multi_key_parser.py --stats            # Показать статистику
"""

import os
import sys
import csv
import json
import time
import sqlite3
import logging
import argparse
from pathlib import Path
from datetime import datetime

# Добавляем cloud/ в путь
SCRIPT_DIR = Path(__file__).parent.resolve()
CLOUD_DIR = SCRIPT_DIR.parent / "cloud" if "Парсинг" in str(SCRIPT_DIR) else SCRIPT_DIR
sys.path.insert(0, str(CLOUD_DIR))

from multi_key_manager import MultiKeyManager

# Загрузка .env
try:
    from dotenv import load_dotenv
    for p in [SCRIPT_DIR / ".env", SCRIPT_DIR.parent / ".env", CLOUD_DIR / ".env"]:
        if p.exists():
            load_dotenv(p)
            break
except ImportError:
    pass

logging.basicConfig(
    format='%(asctime)s [Parser] %(levelname)s: %(message)s',
    level=logging.INFO
)
logger = logging.getLogger("multi_key_parser")

# ──────────── Конфигурация ────────────

PROJECT_ROOT = Path(r"C:\Users\Владимир\Desktop\VAllround_Labs")
SQLITE_DB = PROJECT_ROOT / "data" / "vallround_shared_memory.sqlite"
OUTPUT_DIR = PROJECT_ROOT / "data" / "parsed_results"
OUTPUT_CSV = OUTPUT_DIR / f"parsed_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"

# Модель по умолчанию
DEFAULT_MODEL = "gemini-2.0-flash"

# Промпт для парсинга чертежа
PARSE_PROMPT = """Проанализируй этот PDF-чертёж и извлеки следующие данные в формате JSON:
{
  "kks": "KKS-код оборудования (если есть)",
  "title": "Название чертежа / документа",
  "type": "Тип документа (чертёж, схема, спецификация и т.д.)",
  "revision": "Номер ревизии (если указан)",
  "date": "Дата (если указана)",
  "sheets": "Количество листов",
  "description": "Краткое описание содержимого (1-2 предложения)",
  "equipment": ["Список оборудования, упомянутого в документе"]
}

Если какое-то поле невозможно определить, поставь null.
Ответ ТОЛЬКО в формате JSON, без пояснений."""


class MultiKeyParser:
    """Парсер архива с мульти-ключевой ротацией."""
    
    def __init__(self, exclude_accounts=None, model=DEFAULT_MODEL):
        self.model = model
        self.mkm = MultiKeyManager(exclude_accounts=exclude_accounts or ["secondary"])
        self.results = []
        self.start_time = 0.0
        
    def load_queue_from_sqlite(self, limit=None) -> list[dict]:
        """Загружает очередь файлов из SQLite."""
        if not SQLITE_DB.exists():
            logger.error(f"❌ БД не найдена: {SQLITE_DB}")
            return []
        
        conn = sqlite3.connect(str(SQLITE_DB))
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        # Пробуем разные варианты структуры таблицы
        try:
            # Вариант 1: таблица file_queue с полем status
            query = "SELECT * FROM file_queue WHERE status = 'pending'"
            if limit:
                query += f" LIMIT {limit}"
            cursor.execute(query)
        except sqlite3.OperationalError:
            try:
                # Вариант 2: таблица files
                query = "SELECT * FROM files"
                if limit:
                    query += f" LIMIT {limit}"
                cursor.execute(query)
            except sqlite3.OperationalError:
                # Показываем доступные таблицы
                cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
                tables = [row[0] for row in cursor.fetchall()]
                logger.error(f"❌ Не найдена таблица очереди. Доступные таблицы: {tables}")
                conn.close()
                return []
        
        rows = [dict(row) for row in cursor.fetchall()]
        conn.close()
        logger.info(f"📂 Загружено файлов из очереди: {len(rows)}")
        return rows
    
    def load_queue_from_csv(self, csv_path: str, limit=None) -> list[dict]:
        """Загружает очередь из CSV-файла (альтернативный источник)."""
        rows = []
        with open(csv_path, 'r', encoding='utf-8-sig') as f:
            reader = csv.DictReader(f, delimiter=';')
            for i, row in enumerate(reader):
                if limit and i >= limit:
                    break
                rows.append(dict(row))
        logger.info(f"📂 Загружено файлов из CSV: {len(rows)}")
        return rows
    
    def parse_file(self, file_info: dict, dry_run=False) -> dict:
        """
        Парсит один файл, используя следующий доступный ключ.
        
        Args:
            file_info: словарь с информацией о файле (путь, имя, и т.д.)
            dry_run: если True, не делает реальных запросов
            
        Returns:
            Словарь с результатом парсинга
        """
        file_path = file_info.get("path") or file_info.get("file_path") or file_info.get("Путь Сеть", "")
        file_name = file_info.get("name") or file_info.get("file_name") or file_info.get("Лист/Имя", "unknown")
        
        result = {
            "file_name": file_name,
            "file_path": file_path,
            "timestamp": datetime.now().isoformat(),
            "status": "pending",
            "key_used": None,
            "parsed_data": None,
            "error": None,
            "tokens_used": 0,
        }
        
        if dry_run:
            # В режиме dry-run: берём ключ, логируем, но не отправляем запрос
            slot = self.mkm.get_next()
            if slot:
                result["key_used"] = slot.key_id
                result["status"] = "dry_run"
                self.mkm.report_success(slot, tokens=0)
                logger.info(f"[DRY-RUN] {slot.key_id} → {file_name}")
            return result
        
        # Реальный запрос
        # 'Таскаем квоту': если файл тяжелый (напр. > 30 стр или > 10MB), просим Pro-ключ
        pages = int(file_info.get("Листов", 0) or 0)
        size_mb = float(file_info.get("Размер МБ", 0) or 0)
        is_heavy = pages > 30 or size_mb > 10.0
        
        slot = self.mkm.get_next(prefer_pro=is_heavy)
        if not slot:
            result["status"] = "error"
            result["error"] = "Нет доступных ключей"
            logger.error(f"❌ Нет доступных ключей для {file_name}")
            return result
        
        # Если мы получили Pro-ключ для обычного файла (потому что другие заняты) — тоже ок
        if slot.is_pro:
            logger.info(f"🚀 Использую Pro-квоту ({slot.key_id}) для {'тяжёлого ' if is_heavy else ''}файла {file_name}")
        
        result["key_used"] = slot.key_id
        
        try:
            from google import genai
            client = genai.Client(api_key=slot.api_key)
            
            # Формируем запрос
            prompt = f"Файл: {file_name}\nПуть: {file_path}\n\n{PARSE_PROMPT}"
            
            response = client.models.generate_content(
                model=self.model,
                contents=prompt
            )
            
            # Считаем токены
            tokens = 0
            if response.usage_metadata:
                tokens = getattr(response.usage_metadata, 'total_token_count', 0)
            
            result["status"] = "success"
            result["tokens_used"] = tokens
            result["parsed_data"] = response.text
            
            self.mkm.report_success(slot, tokens=tokens)
            logger.info(f"✅ {slot.key_id} → {file_name} ({tokens} tok)")
            
        except Exception as e:
            error_str = str(e)
            result["status"] = "error"
            result["error"] = error_str[:200]
            
            # Определяем код ошибки
            error_code = 0
            if "429" in error_str:
                error_code = 429
            elif "503" in error_str:
                error_code = 503
            elif "403" in error_str:
                error_code = 403
            
            self.mkm.report_error(slot, error_code=error_code)
            logger.warning(f"❌ {slot.key_id} → {file_name}: {error_str[:100]}")
        
        return result
    
    def run(self, limit=None, dry_run=False, source_csv=None):
        """
        Основной цикл парсинга.
        
        Args:
            limit: максимальное количество файлов (None = все)
            dry_run: тестовый режим без реальных запросов
            source_csv: путь к CSV-файлу (вместо SQLite)
        """
        self.start_time = time.time()
        
        # 1. Проверяем ключи
        logger.info("=" * 60)
        logger.info("🔍 Проверка ключей...")
        self.mkm.ping_all(model=self.model)
        
        alive = sum(1 for s in self.mkm.keys if s.ping_ok and not s.disabled)
        if alive == 0:
            logger.error("❌ Нет доступных ключей! Парсинг невозможен.")
            return
        
        logger.info(f"✅ Активных ключей: {alive}")
        
        # 2. Загружаем очередь
        if source_csv:
            queue = self.load_queue_from_csv(source_csv, limit=limit)
        else:
            queue = self.load_queue_from_sqlite(limit=limit)
        
        if not queue:
            logger.warning("⚠ Очередь пуста. Нечего парсить.")
            return
        
        total = len(queue)
        logger.info(f"📋 Начинаю парсинг: {total} файлов, {alive} ключей" +
                     (" [DRY-RUN]" if dry_run else ""))
        logger.info("=" * 60)
        
        # 3. Создаём выходную папку
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        
        # 4. Основной цикл
        for i, file_info in enumerate(queue, 1):
            result = self.parse_file(file_info, dry_run=dry_run)
            self.results.append(result)
            
            # Прогресс каждые 50 файлов
            if i % 50 == 0 or i == total:
                elapsed = time.time() - self.start_time
                rate = i / elapsed * 3600 if elapsed > 0 else 0
                success = sum(1 for r in self.results if r["status"] in ("success", "dry_run"))
                errors = sum(1 for r in self.results if r["status"] == "error")
                
                logger.info(
                    f"📊 Прогресс: {i}/{total} ({i/total*100:.1f}%) | "
                    f"✅ {success} | ❌ {errors} | "
                    f"⏱ {rate:.0f} файлов/час | "
                    f"Прошло: {elapsed/60:.1f} мин"
                )
        
        # 5. Сохраняем результаты
        self._save_results()
        
        # 6. Итоговая статистика
        elapsed = time.time() - self.start_time
        self._print_summary(elapsed)
    
    def _save_results(self):
        """Сохраняет результаты в CSV."""
        if not self.results:
            return
        
        csv_path = OUTPUT_CSV
        with open(csv_path, 'w', encoding='utf-8-sig', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=self.results[0].keys(), delimiter=';')
            writer.writeheader()
            writer.writerows(self.results)
        
        logger.info(f"💾 Результаты сохранены: {csv_path}")
        
        # Также сохраняем JSON
        json_path = csv_path.with_suffix('.json')
        with open(json_path, 'w', encoding='utf-8') as f:
            json.dump(self.results, f, ensure_ascii=False, indent=2)
        
        logger.info(f"💾 JSON сохранён: {json_path}")
    
    def _print_summary(self, elapsed: float):
        """Печатает итоговую статистику."""
        total = len(self.results)
        success = sum(1 for r in self.results if r["status"] in ("success", "dry_run"))
        errors = sum(1 for r in self.results if r["status"] == "error")
        tokens = sum(r.get("tokens_used", 0) for r in self.results)
        
        print("\n" + "=" * 60)
        print("📊 ИТОГОВАЯ СТАТИСТИКА")
        print("=" * 60)
        print(f"  Файлов обработано: {total}")
        print(f"  Успешно: {success} ✅")
        print(f"  Ошибок: {errors} ❌")
        print(f"  Токенов использовано: {tokens:,}")
        print(f"  Время: {elapsed/60:.1f} мин ({elapsed/3600:.2f} ч)")
        if elapsed > 0:
            print(f"  Скорость: {total/elapsed*3600:.0f} файлов/час")
        print()
        print(self.mkm.get_stats_text())
        print("=" * 60)


# ──────────── CLI ────────────

def main():
    parser = argparse.ArgumentParser(
        description="Парсер архива с мульти-ключевой ротацией",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Примеры:
  python multi_key_parser.py --ping-only           # Проверить ключи
  python multi_key_parser.py --dry-run --limit 10   # Тест без запросов
  python multi_key_parser.py --limit 100             # Обработать 100 файлов
  python multi_key_parser.py                         # Запустить на весь архив
        """
    )
    parser.add_argument("--ping-only", action="store_true",
                        help="Только проверить ключи (без парсинга)")
    parser.add_argument("--dry-run", action="store_true",
                        help="Тестовый режим: берёт ключи, но не делает запросов")
    parser.add_argument("--limit", type=int, default=None,
                        help="Максимальное количество файлов для обработки")
    parser.add_argument("--csv", type=str, default=None,
                        help="Путь к CSV-файлу с очередью (вместо SQLite)")
    parser.add_argument("--model", type=str, default=DEFAULT_MODEL,
                        help=f"Модель Gemini (по умолчанию: {DEFAULT_MODEL})")
    parser.add_argument("--exclude", nargs="*", default=["secondary"],
                        help="Аккаунты для исключения (по умолчанию: secondary)")
    parser.add_argument("--stats", action="store_true",
                        help="Показать текущую статистику ключей")
    
    args = parser.parse_args()
    
    mkp = MultiKeyParser(
        exclude_accounts=args.exclude,
        model=args.model
    )
    
    if args.ping_only:
        print("=" * 60)
        print("🔍 PING-ТЕСТ ВСЕХ API-КЛЮЧЕЙ")
        print("=" * 60)
        results = mkp.mkm.ping_all(model=args.model)
        print()
        for r in results:
            print(f"  {r['status']}  {r['key_id']}  ({r['latency_ms']}ms)")
        alive = sum(1 for r in results if r["status"] == "✅")
        print(f"\n✅ {alive}/{len(results)} ключей активны")
        if alive > 0:
            rpm = alive * 14
            print(f"📈 Макс. скорость: {rpm} RPM → {rpm * 60:,} файлов/час")
            print(f"⏱  Весь архив (51 239): ~{51239 / (rpm * 60):.1f} часов")
        return
    
    if args.stats:
        print(mkp.mkm.get_stats_text())
        return
    
    # Основной запуск
    mkp.run(
        limit=args.limit,
        dry_run=args.dry_run,
        source_csv=args.csv
    )


if __name__ == "__main__":
    main()
