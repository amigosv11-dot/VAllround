#!/usr/bin/env python3
"""
batch_smart.py — Smart Batch Parser с объединением файлов
════════════════════════════════════════════════════════════════════════════════

Читает D:/VAllround_Labs2/latest_versions_full.csv
Группирует файлы по кол-ву листов → отправляет батчем в Gemini
50% скидка на batch API + объединение однолистовых в пачки

Стратегия группировки (чтобы не вылезти за контекст 2.5-flash):
  1 лист   → до 10 файлов в одном запросе
  2-3 листа → до 5 файлов
  4-10 листов → до 3 файлов
  11-20 листов → до 2 файлов
  21+  листов → 1 файл на запрос

Один запрос батча = один generate_content с N PDF частями.
Ответ = JSON-массив из N объектов (nodes/edges для каждого документа).

Использование:
  python batch_smart.py --limit 1000 --dry-run    # план без API
  python batch_smart.py --limit 1000              # отправить батч
  python batch_smart.py --status                  # статус последнего батча
  python batch_smart.py --extract                 # сохранить результаты
  python batch_smart.py --run --limit 1000        # всё вместе + ждать
"""

import os
import sys
import csv
import json
import time
import sqlite3
import logging
import argparse
import hashlib
from pathlib import Path
from datetime import datetime
from collections import defaultdict
from dotenv import load_dotenv

from google import genai
from google.genai import types

try:
    import fitz
    PYMUPDF_AVAILABLE = True
except ImportError:
    PYMUPDF_AVAILABLE = False


# ════════════════════════════════════════════════════════════════════════════
# КОНФИГУРАЦИЯ
# ════════════════════════════════════════════════════════════════════════════

ENV_PATH = Path(__file__).parent / "01.Парсинг" / "cloud" / ".env"
load_dotenv(ENV_PATH)

# Только главный аккаунт (key1) для батча
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
if not GEMINI_API_KEY:
    print("❌ GEMINI_API_KEY не найден в .env")
    sys.exit(1)

BATCH_MODEL = "gemini-2.5-flash"

# Пути
CSV_PATH      = Path(r"D:/VAllround_Labs2/latest_versions_full.csv")
PROJECT_ROOT  = Path(__file__).parent.resolve()
DB_PATH       = PROJECT_ROOT / "data" / "parsing_v6.db"
RESULTS_DIR   = PROJECT_ROOT / "results" / "batch_smart"
JOBS_DIR      = PROJECT_ROOT / "batch_jobs"

if not DB_PATH.exists():
    _legacy = Path(r"C:\Users\v.saltukov\Desktop\Parsing_KKS\New\parsing_v6.db")
    if _legacy.exists():
        DB_PATH = _legacy

TABLE_NAME = "parsing_history"

# Лимиты группировки
# Максимум листов на один запрос (~5k токенов/лист → 100k токенов max)
MAX_SHEETS_PER_REQUEST = 20
MAX_FILES_BY_SHEETS = {
    1:  10,   # однолистовые — до 10 в пачке
    2:   5,
    3:   5,
    5:   3,
    10:  2,
    999: 1,   # 11+ листов — по одному
}
DIRECT_MAX_BYTES = 15 * 1024 * 1024  # 15 МБ — батч через bytes

POLL_INTERVAL = 60    # сек
MAX_POLL_HOURS = 25

# CSV колонки (0-based)
COL_PROJECT  = 0   # ProjectCode
COL_TYPE     = 1   # Type
COL_DESC     = 2   # Description
COL_DATE     = 3   # Date
COL_PATH     = 4   # Path
COL_SHEETS   = 5   # Sheets
COL_SIZE     = 6   # Size


# ════════════════════════════════════════════════════════════════════════════
# ПРОМПТЫ
# ════════════════════════════════════════════════════════════════════════════

PROMPT_SINGLE = """\
Ты — эксперт по граф-БД АЭС (Neo4j). Извлеки граф из документа.
Верни ТОЛЬКО валидный JSON, без текста вне JSON.

{
  "nodes": [{"id":"...","type":"Equipment|Cable|Room|Zone|System|Panel|Sensor|Document",
             "kks":null,"label":"...",
             "properties":{"description":null,"voltage":null,"cable_spec":null,
                           "room":null,"axes":null,"elevation":null,"date":null}}],
  "edges": [{"from":"...","to":"...","type":"LOCATED_IN|CONNECTED_TO|FEEDS|CONTROLS|PART_OF|DOCUMENTED_IN",
             "properties":{"length_m":null,"route":null,"note":null}}],
  "source_doc":{"id":"doc-1","type":"Document","kks":null,"label":"документ",
                "properties":{"doc_number":null,"date":null,"doc_type":"other"}},
  "full_text":"полный текст документа без пропусков",
  "confidence":0.95,
  "graph_stats":{"nodes_count":0,"edges_count":0,"warnings":[]}
}
Правила: KKS→узел, кабель→Cable+2×CONNECTED_TO, помещение→Room+LOCATED_IN,
все KKS→DOCUMENTED_IN source_doc. full_text=ВЕСЬ текст. Неизвестное=null.
"""

PROMPT_MULTI = """\
Ты — эксперт по граф-БД АЭС (Neo4j).
Приложено {n} документов. Обработай КАЖДЫЙ отдельно.
Верни JSON-массив ровно из {n} объектов в том же порядке что и документы.

Формат каждого объекта:
{{
  "nodes": [{{"id":"...","type":"Equipment|Cable|Room|Zone|System|Panel|Sensor|Document",
              "kks":null,"label":"...",
              "properties":{{"description":null,"voltage":null,"cable_spec":null,
                             "room":null,"axes":null,"elevation":null,"date":null}}}}],
  "edges": [{{"from":"...","to":"...","type":"LOCATED_IN|CONNECTED_TO|FEEDS|CONTROLS|PART_OF|DOCUMENTED_IN",
              "properties":{{"length_m":null,"route":null,"note":null}}}}],
  "source_doc":{{"id":"doc-{{i}}","type":"Document","kks":null,"label":"документ {{i}}",
                 "properties":{{"doc_number":null,"date":null,"doc_type":"other"}}}},
  "full_text":"полный текст документа без пропусков",
  "confidence":0.95,
  "graph_stats":{{"nodes_count":0,"edges_count":0,"warnings":[]}}
}}

ВАЖНО:
- Вернуть ровно {n} объектов в массиве
- Каждый объект = один документ в порядке приложения
- full_text каждого документа отдельно
- Неизвестное = null
"""


# ════════════════════════════════════════════════════════════════════════════
# ЛОГГЕР
# ════════════════════════════════════════════════════════════════════════════

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("batch_smart.log", encoding="utf-8"),
    ],
)
log = logging.getLogger("batch_smart")


# ════════════════════════════════════════════════════════════════════════════
# УТИЛИТЫ
# ════════════════════════════════════════════════════════════════════════════

def file_hash6(fp: str) -> str:
    return hashlib.md5(fp.encode("utf-8")).hexdigest()[:6]

def result_stem(fp: str) -> str:
    return f"{Path(os.path.basename(fp)).stem}_{file_hash6(fp)}"

def parse_json_safe(text: str):
    if not text:
        return None
    txt = text.strip()
    if txt.startswith("```"):
        lines = txt.split("\n")
        lines = lines[1:-1] if lines and lines[-1].strip() == "```" else lines[1:]
        txt = "\n".join(lines).strip()
    try:
        return json.loads(txt)
    except Exception:
        return None

def save_job(job_id: str, meta: dict) -> Path:
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    safe_id = job_id.replace("/", "_").replace(":", "_")
    jf = JOBS_DIR / f"{safe_id}.json"
    jf.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    log.info(f"💾 Job сохранён: {jf}")
    return jf

def load_last_job() -> dict:
    if not JOBS_DIR.exists():
        log.error("❌ Нет сохранённых jobs")
        sys.exit(1)
    jobs = sorted(JOBS_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not jobs:
        log.error("❌ Нет сохранённых jobs")
        sys.exit(1)
    meta = json.loads(jobs[0].read_text(encoding="utf-8"))
    log.info(f"📂 Загружен job: {meta['job_id']}")
    return meta

def db_update(cursor, file_path: str, status: str, err: str, json_path: str) -> None:
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    cursor.execute(
        f"UPDATE {TABLE_NAME} SET status=?, error_message=?, "
        f"parser_version='batch_smart_v1', json_output_path=?, last_scanned=? "
        f"WHERE file_path=?",
        (status, err, json_path, now, file_path),
    )
    if cursor.rowcount == 0:
        log.debug(f"БД не нашёл: {file_path}")


# ════════════════════════════════════════════════════════════════════════════
# ШАГ 1: ЧТЕНИЕ CSV + ФОРМИРОВАНИЕ ГРУПП
# ════════════════════════════════════════════════════════════════════════════

def max_files_for_sheets(sheets: int) -> int:
    """Максимум файлов в одном запросе исходя из кол-ва листов."""
    for threshold in sorted(MAX_FILES_BY_SHEETS.keys()):
        if sheets <= threshold:
            return MAX_FILES_BY_SHEETS[threshold]
    return 1


def load_csv_index(csv_path: Path) -> dict[str, dict]:
    """
    Читает CSV и возвращает словарь path → {sheets, size, type, project_code}.
    Path нормализуется к нижнему регистру для надёжного поиска.
    """
    index = {}
    if not csv_path.exists():
        log.warning(f"⚠️ CSV не найден: {csv_path}")
        return index
    try:
        with open(csv_path, encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f, delimiter=",")
            header = next(reader, None)
            for row in reader:
                if len(row) <= COL_PATH:
                    continue
                fp = row[COL_PATH].strip()
                if not fp:
                    continue
                try:
                    sheets = int(row[COL_SHEETS].strip()) if len(row) > COL_SHEETS else 1
                except ValueError:
                    sheets = 1
                try:
                    size = int(row[COL_SIZE].strip()) if len(row) > COL_SIZE else 0
                except ValueError:
                    size = 0
                index[fp.lower()] = {
                    "path":         fp,
                    "sheets":       max(sheets, 1),
                    "size":         size,
                    "type":         row[COL_TYPE].strip() if len(row) > COL_TYPE else "",
                    "project_code": row[COL_PROJECT].strip() if len(row) > COL_PROJECT else "",
                    "description":  row[COL_DESC].strip() if len(row) > COL_DESC else "",
                }
    except Exception as e:
        log.error(f"❌ Ошибка чтения CSV: {e}")
    log.info(f"📊 CSV загружен: {len(index):,} записей")
    return index


def get_sheets(fp: str, csv_index: dict) -> int:
    """Возвращает кол-во листов из CSV. Fallback: PyMuPDF. Fallback: 1."""
    info = csv_index.get(fp.lower())
    if info:
        return info["sheets"]
    # Fallback через PyMuPDF
    if PYMUPDF_AVAILABLE and os.path.exists(fp):
        try:
            doc = fitz.open(fp)
            n = len(doc)
            doc.close()
            return max(n, 1)
        except Exception:
            pass
    return 1


def build_groups(file_paths: list[str], csv_index: dict) -> list[list[str]]:
    """
    Группирует файлы для объединения в один запрос.

    Правила:
    - Файлы группируются по кол-ву листов
    - Суммарно листов в группе <= MAX_SHEETS_PER_REQUEST
    - Файлы >= DIRECT_MAX_BYTES не объединяем (слишком большие для bytes)
    - Разные ProjectCode можно объединять — модель всё равно разберёт
    """
    # Сортируем по кол-ву листов (мелкие первыми)
    annotated = []
    for fp in file_paths:
        sheets    = get_sheets(fp, csv_index)
        file_size = os.path.getsize(fp) if os.path.exists(fp) else 0
        annotated.append((fp, sheets, file_size))
    annotated.sort(key=lambda x: x[1])

    groups: list[list[str]] = []
    current_group: list[str] = []
    current_sheets = 0
    current_max_files = 99

    for fp, sheets, file_size in annotated:
        # Крупный файл — всегда отдельно
        if file_size >= DIRECT_MAX_BYTES:
            if current_group:
                groups.append(current_group)
                current_group = []
                current_sheets = 0
            groups.append([fp])
            continue

        max_f = max_files_for_sheets(sheets)

        # Начинаем новую группу если:
        # - добавление превысит MAX_SHEETS_PER_REQUEST
        # - превышен max файлов для текущего размера
        # - разница в листах слишком большая (смешивать 1-лист и 15-лист странно)
        if current_group:
            first_sheets = get_sheets(current_group[0], csv_index)
            too_many_sheets  = current_sheets + sheets > MAX_SHEETS_PER_REQUEST
            too_many_files   = len(current_group) >= current_max_files
            too_different    = sheets > first_sheets * 5  # слишком разные

            if too_many_sheets or too_many_files or too_different:
                groups.append(current_group)
                current_group = []
                current_sheets = 0

        if not current_group:
            current_max_files = max_f

        current_group.append(fp)
        current_sheets += sheets

    if current_group:
        groups.append(current_group)

    # Статистика
    sizes = defaultdict(int)
    for g in groups:
        sizes[len(g)] += 1
    log.info(
        f"📦 Групп: {len(groups)} | "
        + " | ".join(f"{n}файлов×{cnt}" for n, cnt in sorted(sizes.items()))
    )
    return groups


# ════════════════════════════════════════════════════════════════════════════
# ШАГ 2: ПОДГОТОВКА ЗАПРОСОВ
# ════════════════════════════════════════════════════════════════════════════

def build_request(group: list[str], group_idx: int) -> dict | None:
    """
    Формирует один batch-запрос для группы файлов.
    Возвращает None если все файлы недоступны.
    """
    parts = []
    valid_paths = []

    for fp in group:
        if not os.path.exists(fp):
            log.warning(f"⚠️ Не найден: {fp}")
            continue
        file_size = os.path.getsize(fp)
        if file_size == 0:
            log.warning(f"⚠️ Пустой: {fp}")
            continue
        if file_size >= DIRECT_MAX_BYTES:
            log.warning(f"⚠️ Слишком большой ({file_size//1024//1024}МБ): {os.path.basename(fp)}")
            continue
        try:
            pdf_bytes = open(fp, "rb").read()
            parts.append({
                "inline_data": {
                    "mime_type": "application/pdf",
                    "data": pdf_bytes,
                }
            })
            valid_paths.append(fp)
        except Exception as e:
            log.error(f"❌ Чтение {fp}: {e}")

    if not valid_paths:
        return None

    n = len(valid_paths)
    prompt_text = PROMPT_SINGLE if n == 1 else PROMPT_MULTI.format(n=n)
    parts.append({"text": prompt_text})

    # custom_id кодирует все пути через разделитель
    custom_id = "||".join(result_stem(fp) for fp in valid_paths)
    # Укорачиваем если слишком длинный
    if len(custom_id) > 200:
        custom_id = f"group_{group_idx}_{file_hash6(custom_id)}"

    return {
        "custom_id":   custom_id,
        "file_paths":  valid_paths,
        "n_files":     n,
        "contents":    [{"parts": parts}],
    }


# ════════════════════════════════════════════════════════════════════════════
# ШАГ 3: ОТПРАВКА БАТЧА
# ════════════════════════════════════════════════════════════════════════════

def submit_batch(requests: list[dict], dry_run: bool = False) -> str | None:
    """Отправляет батч и возвращает job_id."""
    log.info(f"📊 Запросов: {len(requests)} (файлов: {sum(r['n_files'] for r in requests)})")

    # Оценка стоимости
    total_files  = sum(r["n_files"] for r in requests)
    est_tokens   = total_files * 22_000   # ~22k токенов/файл из реального замера
    est_regular  = (est_tokens / 1_000_000) * 0.30 + (est_tokens * 0.3 / 1_000_000) * 2.50
    est_batch    = est_regular * 0.50     # 50% скидка

    log.info(
        f"💰 Оценка стоимости:\n"
        f"   Файлов:        {total_files:,}\n"
        f"   Запросов:      {len(requests):,} (объединение {'✓' if len(requests) < total_files else '✗'})\n"
        f"   Est. токенов:  ~{est_tokens:,}\n"
        f"   Обычная цена:  ~${est_regular:.2f}\n"
        f"   Batch (50%):   ~${est_batch:.2f}\n"
        f"   Экономия:      ~${est_regular - est_batch:.2f}"
    )

    if dry_run:
        log.info("[DRY RUN] Отправка не выполнена")
        # Показываем первые 5 групп
        for i, r in enumerate(requests[:5]):
            fps = [os.path.basename(fp) for fp in r["file_paths"]]
            log.info(f"  Группа {i+1} ({r['n_files']} файлов): {', '.join(fps[:3])}{'...' if len(fps)>3 else ''}")
        return None

    client = genai.Client(api_key=GEMINI_API_KEY)

    # Формируем список GenerateContentRequest
    batch_reqs = []
    for req in requests:
        # Конвертируем parts в types.Part
        contents_parts = []
        for part in req["contents"][0]["parts"]:
            if "inline_data" in part:
                contents_parts.append(
                    types.Part.from_bytes(
                        data=part["inline_data"]["data"],
                        mime_type=part["inline_data"]["mime_type"],
                    )
                )
            elif "text" in part:
                contents_parts.append(types.Part.from_text(text=part["text"]))

        batch_reqs.append(
            types.EmbedContentRequest(
                content=types.Content(parts=contents_parts)
            )
        )

    # Правильный формат для batch generate_content
    inline_reqs = []
    for req in requests:
        contents_parts = []
        for part in req["contents"][0]["parts"]:
            if "inline_data" in part:
                contents_parts.append(
                    types.Part.from_bytes(
                        data=part["inline_data"]["data"],
                        mime_type=part["inline_data"]["mime_type"],
                    )
                )
            elif "text" in part:
                contents_parts.append(types.Part.from_text(text=part["text"]))

        inline_reqs.append(
            types.GenerateContentRequest(
                model=f"models/{BATCH_MODEL}",
                contents=[types.Content(parts=contents_parts)],
                generation_config=types.GenerationConfig(
                    response_mime_type="application/json",
                    temperature=0,
                ),
            )
        )

    log.info(f"🚀 Отправка батча: {len(inline_reqs)} запросов → {BATCH_MODEL}")

    try:
        job = client.batches.create(
            model=BATCH_MODEL,
            src=inline_reqs,
            config=types.CreateBatchJobConfig(
                display_name=f"batch_smart_{datetime.now().strftime('%Y%m%d_%H%M%S')}",
            ),
        )
        job_id = job.name
        log.info(f"✅ Батч создан: {job_id} | статус: {job.state.name}")

        # Сохраняем маппинг custom_id → file_paths
        file_map = {r["custom_id"]: r["file_paths"] for r in requests}
        meta = {
            "job_id":       job_id,
            "model":        BATCH_MODEL,
            "submitted_at": datetime.now().isoformat(),
            "n_requests":   len(requests),
            "n_files":      total_files,
            "file_map":     file_map,
        }
        save_job(job_id.replace("/", "_"), meta)
        return job_id

    except Exception as e:
        log.error(f"❌ Ошибка создания батча: {e}")
        if "not supported" in str(e).lower() or "404" in str(e):
            log.error(
                "💡 Возможные причины:\n"
                "   1. Ключ не на paid tier\n"
                "   2. Batch API недоступен в регионе\n"
                "   3. Модель не поддерживает batch\n"
                "   Попробуйте: --model gemini-2.0-flash"
            )
        raise


# ════════════════════════════════════════════════════════════════════════════
# ШАГ 4: POLLING
# ════════════════════════════════════════════════════════════════════════════

def poll_batch(job_id: str, wait: bool = True) -> str:
    client = genai.Client(api_key=GEMINI_API_KEY)
    start  = time.time()

    while True:
        try:
            job   = client.batches.get(name=job_id)
            state = job.state.name
            done  = getattr(job, "completed_count", 0) or 0
            total = getattr(job, "total_count", 0) or 0
            fails = getattr(job, "failed_count", 0) or 0
            elapsed_m = (time.time() - start) / 60

            log.info(
                f"📊 {job_id.split('/')[-1]} | {state} | "
                f"{done}/{total} done | {fails} failed | "
                f"ждём {elapsed_m:.0f}мин"
            )

            if state in ("JOB_STATE_SUCCEEDED", "JOB_STATE_FAILED", "JOB_STATE_CANCELLED"):
                return state

            if not wait:
                return state

            if time.time() - start > MAX_POLL_HOURS * 3600:
                log.error(f"⏰ Таймаут {MAX_POLL_HOURS}ч")
                return "TIMEOUT"

            time.sleep(POLL_INTERVAL)

        except Exception as e:
            log.error(f"❌ Poll error: {e}")
            if not wait:
                return "ERROR"
            time.sleep(POLL_INTERVAL * 2)


# ════════════════════════════════════════════════════════════════════════════
# ШАГ 5: ИЗВЛЕЧЕНИЕ РЕЗУЛЬТАТОВ
# ════════════════════════════════════════════════════════════════════════════

def extract_results(job_id: str, file_map: dict[str, list[str]]) -> dict:
    """
    Скачивает результаты.
    Для групповых запросов — разбирает JSON-массив и сохраняет каждый файл отдельно.
    """
    client = genai.Client(api_key=GEMINI_API_KEY)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)

    stats = {"ok": 0, "error": 0, "empty": 0, "parse_fail": 0}
    conn   = sqlite3.connect(str(DB_PATH))
    cursor = conn.cursor()
    cursor.execute("PRAGMA journal_mode=WAL;")
    batch_n = 0

    try:
        log.info(f"📥 Скачиваем результаты: {job_id}")
        responses = client.batches.list_results(name=job_id)

        for result in responses:
            custom_id = getattr(result, "custom_id", None)
            file_paths = file_map.get(custom_id, [])

            if not file_paths:
                # Пробуем найти по частичному совпадению
                for k, v in file_map.items():
                    if custom_id and custom_id in k:
                        file_paths = v
                        break

            if not file_paths:
                log.warning(f"⚠️ Нет mapping для custom_id={custom_id}")
                stats["error"] += 1
                continue

            # Ошибка на уровне запроса
            error = getattr(result, "error", None)
            if error:
                err_msg = str(error)[:200]
                log.error(f"❌ Группа {custom_id}: {err_msg}")
                for fp in file_paths:
                    db_update(cursor, fp, "ERROR", err_msg, "")
                    stats["error"] += 1
                batch_n += len(file_paths)
                if batch_n % 50 == 0:
                    conn.commit()
                continue

            # Извлекаем текст ответа
            response_text = _extract_response_text(result)
            if not response_text:
                log.warning(f"⚠️ Пустой ответ для группы {custom_id}")
                for fp in file_paths:
                    db_update(cursor, fp, "ERROR", "Empty batch response", "")
                    stats["empty"] += 1
                continue

            # Парсим JSON
            parsed = parse_json_safe(response_text)
            if parsed is None:
                log.warning(f"⚠️ JSON parse fail для {custom_id}")
                for fp in file_paths:
                    db_update(cursor, fp, "ERROR", "JSON parse failed", "")
                    stats["parse_fail"] += 1
                continue

            # Нормализуем к списку
            if isinstance(parsed, dict):
                parsed = [parsed]

            n_files     = len(file_paths)
            n_responses = len(parsed) if isinstance(parsed, list) else 1

            # Если ответов меньше чем файлов — дублируем последний (защита)
            if isinstance(parsed, list) and n_responses < n_files:
                log.warning(
                    f"⚠️ Ответов {n_responses} < файлов {n_files} в группе {custom_id}. "
                    f"Дополняем последним."
                )
                while len(parsed) < n_files:
                    parsed.append(parsed[-1] if parsed else {})

            # Сохраняем каждый файл
            for i, fp in enumerate(file_paths):
                data = parsed[i] if isinstance(parsed, list) else parsed
                full_text = data.get("full_text", "") if isinstance(data, dict) else ""

                if not full_text:
                    db_update(cursor, fp, "ERROR", "No full_text in response", "")
                    stats["error"] += 1
                    batch_n += 1
                    continue

                if isinstance(data, dict):
                    data.update({
                        "source_file":    fp,
                        "parsed_at":      datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
                        "model_used":     BATCH_MODEL,
                        "parser_version": "batch_smart_v1",
                        "batch_job_id":   job_id,
                        "group_size":     n_files,
                        "group_idx":      i,
                    })

                stem     = result_stem(fp)
                res_json = RESULTS_DIR / f"{stem}.json"
                res_txt  = RESULTS_DIR / f"{stem}.txt"

                res_json.write_text(
                    json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                res_txt.write_text(full_text, encoding="utf-8")

                db_update(cursor, fp, "SUCCESS", "", str(res_json))
                stats["ok"] += 1
                batch_n += 1

                gs = data.get("graph_stats", {}) if isinstance(data, dict) else {}
                log.info(
                    f"✅ {os.path.basename(fp)} "
                    f"| N:{gs.get('nodes_count',0)} E:{gs.get('edges_count',0)} "
                    f"| conf:{data.get('confidence','?') if isinstance(data, dict) else '?'}"
                    + (f" [группа {n_files}]" if n_files > 1 else "")
                )

                if batch_n % 50 == 0:
                    conn.commit()
                    log.info(f"💾 Коммит: {batch_n} записей")

    finally:
        conn.commit()
        conn.close()

    return stats


def _extract_response_text(result) -> str:
    """Извлекает текст ответа из batch result объекта."""
    try:
        resp = getattr(result, "response", None)
        if resp:
            # Вариант 1: response.text
            text = getattr(resp, "text", None)
            if text:
                return text
            # Вариант 2: response.candidates[0].content.parts[0].text
            candidates = getattr(resp, "candidates", [])
            if candidates:
                parts = getattr(candidates[0].content, "parts", [])
                if parts:
                    return getattr(parts[0], "text", "")
    except Exception as e:
        log.debug(f"_extract_response_text: {e}")
    return ""


# ════════════════════════════════════════════════════════════════════════════
# MAIN
# ════════════════════════════════════════════════════════════════════════════

def main():
    global BATCH_MODEL
    ap = argparse.ArgumentParser(description="Smart Batch Parser")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--submit",  action="store_true", help="Отправить батч")
    mode.add_argument("--status",  action="store_true", help="Статус последнего батча")
    mode.add_argument("--extract", action="store_true", help="Сохранить результаты")
    mode.add_argument("--run",     action="store_true", help="Submit + poll + extract")

    ap.add_argument("--limit",     type=int,  default=1_000)
    ap.add_argument("--statuses",  nargs="+", default=["pending","ERROR","TIMEOUT"])
    ap.add_argument("--pattern",   type=str,  default=None)
    ap.add_argument("--dry-run",   action="store_true")
    ap.add_argument("--model",     type=str,  default=BATCH_MODEL)
    ap.add_argument("--job-id",    type=str,  default=None)
    ap.add_argument("--csv",       type=str,  default=str(CSV_PATH))
    args = ap.parse_args()

    BATCH_MODEL = args.model

    # ── --status ──────────────────────────────────────────────────────────────
    if args.status:
        meta   = load_last_job() if not args.job_id else {"job_id": args.job_id}
        state  = poll_batch(meta["job_id"], wait=False)
        print(f"\nСтатус: {state}\n")
        return

    # ── --extract ─────────────────────────────────────────────────────────────
    if args.extract:
        meta   = load_last_job() if not args.job_id else {"job_id": args.job_id}
        if "file_map" not in meta:
            log.error("❌ file_map не найден в job файле")
            sys.exit(1)
        stats  = extract_results(meta["job_id"], meta["file_map"])
        _print_stats(stats)
        return

    # ── --submit / --run ──────────────────────────────────────────────────────
    csv_path = Path(args.csv)
    log.info(f"📊 Загрузка CSV: {csv_path}")
    csv_index = load_csv_index(csv_path)

    if not DB_PATH.exists():
        log.error(f"❌ БД не найдена: {DB_PATH}")
        sys.exit(1)

    # Загружаем очередь из БД
    conn   = sqlite3.connect(str(DB_PATH))
    cursor = conn.cursor()
    placeholders = ",".join("?" * len(args.statuses))
    query  = f"SELECT file_path FROM {TABLE_NAME} WHERE status IN ({placeholders})"
    params = list(args.statuses)
    if args.pattern:
        query  += " AND file_path LIKE ?"
        params.append(args.pattern)
    cursor.execute(query, params)
    pending = [r[0] for r in cursor.fetchall()]
    conn.close()

    if not pending:
        log.info("🎉 Очередь пуста!")
        sys.exit(0)

    if len(pending) > args.limit:
        pending = pending[:args.limit]

    # Пропускаем уже готовые
    filtered = []
    skipped  = 0
    for fp in pending:
        rj = RESULTS_DIR / f"{result_stem(fp)}.json"
        if rj.exists():
            try:
                ex = json.loads(rj.read_text(encoding="utf-8"))
                if ex.get("full_text") and len(ex["full_text"]) > 100:
                    skipped += 1
                    continue
            except Exception:
                pass
        filtered.append(fp)

    if skipped:
        log.info(f"⏭️ Пропущено готовых: {skipped}")

    if not filtered:
        log.info("🎉 Все готовы!")
        sys.exit(0)

    log.info(f"📋 Файлов к обработке: {len(filtered):,}")

    # Статистика по листам
    sheets_dist = defaultdict(int)
    for fp in filtered[:200]:   # сэмпл
        s = get_sheets(fp, csv_index)
        key = "1" if s == 1 else "2-3" if s <= 3 else "4-10" if s <= 10 else "11+"
        sheets_dist[key] += 1
    if sheets_dist:
        log.info(f"📄 Распределение листов (сэмпл): " +
                 " | ".join(f"{k}:{v}" for k, v in sorted(sheets_dist.items())))

    # Формируем группы
    log.info("⚙️ Формирование групп…")
    groups   = build_groups(filtered, csv_index)
    requests = []
    for i, group in enumerate(groups):
        req = build_request(group, i)
        if req:
            requests.append(req)

    log.info(
        f"📦 Итого запросов: {len(requests)} "
        f"(было бы {len(filtered)} без объединения, "
        f"сэкономлено {len(filtered)-len(requests)} вызовов)"
    )

    if not requests:
        log.error("❌ Нет запросов для отправки")
        sys.exit(1)

    # Отправляем
    job_id = submit_batch(requests, dry_run=args.dry_run)

    if args.dry_run or not job_id:
        return

    log.info(f"✅ Job ID: {job_id}")
    log.info(f"   Статус:    python batch_smart.py --status")
    log.info(f"   Результаты: python batch_smart.py --extract")

    if args.run:
        log.info(f"⏳ Ожидание (каждые {POLL_INTERVAL}с)…")
        state = poll_batch(job_id, wait=True)
        if state != "JOB_STATE_SUCCEEDED":
            log.error(f"❌ Батч завершился: {state}")
            sys.exit(1)
        meta  = load_last_job()
        stats = extract_results(job_id, meta["file_map"])
        _print_stats(stats)


def _print_stats(stats: dict) -> None:
    total = sum(stats.values())
    print(f"""
{'='*55}
Итоги извлечения:
  ✅ Успешно:         {stats['ok']:,}
  ❌ Ошибок API:      {stats['error']:,}
  📭 Пустых ответов:  {stats['empty']:,}
  🔧 JSON parse fail: {stats['parse_fail']:,}
  Всего файлов:       {total:,}
{'='*55}
Результаты: {RESULTS_DIR}
""")


if __name__ == "__main__":
    main()