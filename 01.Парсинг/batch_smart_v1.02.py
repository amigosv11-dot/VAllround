#!/usr/bin/env python3
"""
batch_smart_v1.02.py — Smart Batch Parser v1.02
════════════════════════════════════════════════════════════════════════════════

Изменения v1.02:
   • Модель: gemini-3.1-flash-lite-preview
   • Поддержка нескольких ключей: Использует все 6 ключей из корневого .env
   • Параллельная отправка: Разбивает файлы на N пачек по количеству ключей
   • Мониторинг: Отслеживает статус всех запущенных заданий (jobs)

Использование:
  python batch_smart_v1.02.py --run --limit 1000
"""

import os
import sys
import csv
import json
import time
import re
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

# Пути
PROJECT_ROOT  = Path(__file__).parent.resolve()
ROOT_ENV_PATH = PROJECT_ROOT / ".env"
SUB_ENV_PATH  = PROJECT_ROOT / "01.Парсинг" / "cloud" / ".env"

# Читаем все GEMINI_API_KEY из корневого .env (ручной парсинг т.к. имена одинаковые)
def get_all_keys():
    keys = []
    if ROOT_ENV_PATH.exists():
        content = ROOT_ENV_PATH.read_text(encoding="utf-8")
        keys = re.findall(r'GEMINI_API_KEY="([^"]+)"', content)
    
    # Если в корне нет, пробуем из подпапки (обычным load_dotenv)
    if not keys:
        load_dotenv(SUB_ENV_PATH)
        k = os.getenv("GEMINI_API_KEY")
        if k: keys = [k]
        
    # Удаляем дубликаты
    seen = set()
    unique_keys = []
    for k in keys:
        if k not in seen:
            unique_keys.append(k)
            seen.add(k)
    return unique_keys

API_KEYS = get_all_keys()
if not API_KEYS:
    print("❌ API ключи не найдены в .env")
    sys.exit(1)

BATCH_MODEL = "gemini-3.1-flash-lite-preview"

CSV_PATH      = Path(r"D:/VAllround_Labs2/latest_versions_full.csv")
DB_PATH       = PROJECT_ROOT / "data" / "parsing_v6.db"
RESULTS_DIR   = PROJECT_ROOT / "results" / "batch_smart_v1.02"
JOBS_DIR      = PROJECT_ROOT / "batch_jobs_v1.02"

if not DB_PATH.exists():
    _legacy = Path(r"C:\Users\v.saltukov\Desktop\Parsing_KKS\New\parsing_v6.db")
    if _legacy.exists():
        DB_PATH = _legacy

TABLE_NAME = "parsing_history"

# Лимиты группировки (как в v1.01)
MAX_SHEETS_PER_REQUEST = 20
MAX_FILES_BY_SHEETS = {
    1:  10,   # однолистовые — до 10 в пачке
    2:   5,
    3:   5,
    5:   3,
    10:  2,
    999: 1,   # 11+ листов — по одному
}
DIRECT_MAX_BYTES = 15 * 1024 * 1024  # 15 МБ

POLL_INTERVAL = 60    # сек
MAX_POLL_HOURS = 25

# CSV колонки (0-based)
COL_PROJECT  = 0
COL_TYPE     = 1
COL_DESC     = 2
COL_DATE     = 3
COL_PATH     = 4
COL_SHEETS   = 5
COL_SIZE     = 6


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
        logging.FileHandler("batch_smart_v1.02.log", encoding="utf-8"),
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

def save_session(session_id: str, meta: dict) -> Path:
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    jf = JOBS_DIR / f"session_{session_id}.json"
    jf.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    log.info(f"💾 Session сохранена: {jf}")
    return jf

def load_last_session() -> dict:
    if not JOBS_DIR.exists():
        log.error("❌ Нет сохранённых сессий")
        sys.exit(1)
    sessions = sorted(JOBS_DIR.glob("session_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not sessions:
        log.error("❌ Нет сохранённых сессий")
        sys.exit(1)
    meta = json.loads(sessions[0].read_text(encoding="utf-8"))
    log.info(f"📂 Загружена сессия: {sessions[0].name}")
    return meta

def db_update(cursor, file_path: str, status: str, err: str, json_path: str) -> None:
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    cursor.execute(
        f"UPDATE {TABLE_NAME} SET status=?, error_message=?, "
        f"parser_version='batch_smart_v1.02', json_output_path=?, last_scanned=? "
        f"WHERE file_path=?",
        (status, err, json_path, now, file_path),
    )

def max_files_for_sheets(sheets: int) -> int:
    for threshold in sorted(MAX_FILES_BY_SHEETS.keys()):
        if sheets <= threshold:
            return MAX_FILES_BY_SHEETS[threshold]
    return 1

def load_csv_index(csv_path: Path) -> dict[str, dict]:
    index = {}
    if not csv_path.exists():
        log.warning(f"⚠️ CSV не найден: {csv_path}")
        return index
    try:
        with open(csv_path, encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f, delimiter=",")
            header = next(reader, None)
            for row in reader:
                if len(row) <= COL_PATH: continue
                fp = row[COL_PATH].strip()
                if not fp: continue
                try: sheets = int(row[COL_SHEETS].strip()) if len(row) > COL_SHEETS else 1
                except ValueError: sheets = 1
                try: size = int(row[COL_SIZE].strip()) if len(row) > COL_SIZE else 0
                except ValueError: size = 0
                index[fp.lower()] = {
                    "path": fp, "sheets": max(sheets, 1), "size": size,
                    "type": row[COL_TYPE].strip() if len(row) > COL_TYPE else "",
                    "project_code": row[COL_PROJECT].strip() if len(row) > COL_PROJECT else "",
                }
    except Exception as e:
        log.error(f"❌ Ошибка чтения CSV: {e}")
    log.info(f"📊 CSV загружен: {len(index):,} записей")
    return index

def get_sheets(fp: str, csv_index: dict) -> int:
    info = csv_index.get(fp.lower())
    if info: return info["sheets"]
    if PYMUPDF_AVAILABLE and os.path.exists(fp):
        try:
            doc = fitz.open(fp)
            n = len(doc); doc.close()
            return max(n, 1)
        except: pass
    return 1

def build_groups(file_paths: list[str], csv_index: dict) -> list[list[str]]:
    annotated = []
    for fp in file_paths:
        sheets = get_sheets(fp, csv_index)
        file_size = os.path.getsize(fp) if os.path.exists(fp) else 0
        annotated.append((fp, sheets, file_size))
    annotated.sort(key=lambda x: x[1])

    groups: list[list[str]] = []
    current_group: list[str] = []
    current_sheets = 0
    current_max_files = 99

    for fp, sheets, file_size in annotated:
        if file_size >= DIRECT_MAX_BYTES:
            if current_group: groups.append(current_group); current_group = []; current_sheets = 0
            groups.append([fp]); continue

        max_f = max_files_for_sheets(sheets)
        if current_group:
            first_sheets = get_sheets(current_group[0], csv_index)
            too_many_sheets = current_sheets + sheets > MAX_SHEETS_PER_REQUEST
            too_many_files  = len(current_group) >= current_max_files
            too_different   = sheets > first_sheets * 5

            if too_many_sheets or too_many_files or too_different:
                groups.append(current_group); current_group = []; current_sheets = 0
        if not current_group: current_max_files = max_f
        current_group.append(fp); current_sheets += sheets

    if current_group: groups.append(current_group)
    return groups

def build_request(group: list[str], group_idx: int) -> dict | None:
    parts = []
    valid_paths = []
    for fp in group:
        if not os.path.exists(fp): continue
        if os.path.getsize(fp) == 0: continue
        try:
            pdf_bytes = open(fp, "rb").read()
            parts.append({"inline_data": {"mime_type": "application/pdf", "data": pdf_bytes}})
            valid_paths.append(fp)
        except Exception as e: log.error(f"❌ Чтение {fp}: {e}")

    if not valid_paths: return None
    n = len(valid_paths)
    prompt_text = PROMPT_SINGLE if n == 1 else PROMPT_MULTI.format(n=n)
    parts.append({"text": prompt_text})
    custom_id = "||".join(result_stem(fp) for fp in valid_paths)
    if len(custom_id) > 200: custom_id = f"group_{group_idx}_{file_hash6(custom_id)}"
    return {"custom_id": custom_id, "file_paths": valid_paths, "n_files": n, "contents": [{"parts": parts}]}


# ════════════════════════════════════════════════════════════════════════════
# ОСНОВНАЯ ЛОГИКА
# ════════════════════════════════════════════════════════════════════════════

def submit_multi_batch(requests: list[dict], keys: list[str], dry_run: bool = False) -> str | None:
    session_id = datetime.now().strftime('%Y%m%d_%H%M%S')
    n_keys = len(keys)
    # Разбиваем запросы на пачки по количеству ключей
    request_chunks = [requests[i::n_keys] for i in range(n_keys)]
    
    jobs_info = []
    total_files = 0
    file_map = {}

    log.info(f"🚀 Старт сессии {session_id} | Ключей: {n_keys} | Запросов: {len(requests)}")

    for i, chunk in enumerate(request_chunks):
        if not chunk: continue
        key = keys[i]
        chunk_files = sum(r["n_files"] for r in chunk)
        total_files += chunk_files
        
        log.info(f"🔑 Ключ {i+1}/{n_keys} ({key[:6]}...) | Запросов: {len(chunk)} | Файлов: {chunk_files}")
        
        if dry_run:
            for r in chunk: file_map[r["custom_id"]] = {"paths": r["file_paths"], "key": key}
            jobs_info.append({"job_id": f"dry_run_{i}", "key": key, "state": "JOB_STATE_SUCCEEDED"})
            continue

        try:
            client = genai.Client(api_key=key)
            inline_reqs = []
            for req in chunk:
                parts = []
                for p in req["contents"][0]["parts"]:
                    if "inline_data" in p:
                        parts.append(types.Part.from_bytes(data=p["inline_data"]["data"], mime_type=p["inline_data"]["mime_type"]))
                    elif "text" in p:
                        parts.append(types.Part.from_text(text=p["text"]))
                
                inline_reqs.append(types.GenerateContentRequest(
                    model=f"models/{BATCH_MODEL}",
                    contents=[types.Content(parts=parts)],
                    generation_config=types.GenerationConfig(response_mime_type="application/json", temperature=0),
                ))
            
            job = client.batches.create(
                model=BATCH_MODEL,
                src=inline_reqs,
                config=types.CreateBatchJobConfig(display_name=f"v102_{session_id}_{i}"),
            )
            
            jobs_info.append({"job_id": job.name, "key": key, "state": job.state.name})
            for r in chunk: file_map[r["custom_id"]] = {"paths": r["file_paths"], "key": key}
            log.info(f"✅ Job {i+1} создан: {job.name}")
            
        except Exception as e:
            log.error(f"❌ Ошибка создания Job {i+1}: {e}")

    meta = {
        "session_id": session_id,
        "model": BATCH_MODEL,
        "submitted_at": datetime.now().isoformat(),
        "n_keys": n_keys,
        "n_requests": len(requests),
        "n_files": total_files,
        "jobs": jobs_info,
        "file_map": file_map
    }
    save_session(session_id, meta)
    return session_id if jobs_info else None

def poll_session(session_meta: dict, wait: bool = True):
    start = time.time()
    while True:
        all_done = True
        states = []
        for job in session_meta["jobs"]:
            if job["state"] in ("JOB_STATE_SUCCEEDED", "JOB_STATE_FAILED", "JOB_STATE_CANCELLED"):
                states.append(job["state"])
                continue
            
            try:
                client = genai.Client(api_key=job["key"])
                updated_job = client.batches.get(name=job["job_id"])
                job["state"] = updated_job.state.name
                states.append(job["state"])
                if job["state"] not in ("JOB_STATE_SUCCEEDED", "JOB_STATE_FAILED", "JOB_STATE_CANCELLED"):
                    all_done = False
            except Exception as e:
                log.error(f"❌ Error polling {job['job_id']}: {e}")
                all_done = False
                states.append("ERROR")

        elapsed_m = (time.time() - start) / 60
        log.info(f"📊 Сессия {session_meta['session_id']} | {len(states)} jobs | States: {dict((x,states.count(x)) for x in set(states))} | {elapsed_m:.0f}мин")
        
        if all_done or not wait: return states
        if time.time() - start > MAX_POLL_HOURS * 3600: return states
        time.sleep(POLL_INTERVAL)

def extract_session_results(session_meta: dict):
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    stats = {"ok": 0, "error": 0, "empty": 0, "parse_fail": 0}
    conn = sqlite3.connect(str(DB_PATH))
    cursor = conn.cursor()
    cursor.execute("PRAGMA journal_mode=WAL;")
    
    file_map = session_meta["file_map"]
    
    for job in session_meta["jobs"]:
        job_id = job["job_id"]
        key = job["key"]
        if job["state"] != "JOB_STATE_SUCCEEDED":
            log.warning(f"⏭️ Пропуск Job {job_id} (статус {job['state']})")
            continue
        
        log.info(f"📥 Скачиваем: {job_id}")
        try:
            client = genai.Client(api_key=key)
            responses = client.batches.list_results(name=job_id)
            for result in responses:
                custom_id = getattr(result, "custom_id", None)
                info = file_map.get(custom_id)
                if not info: continue
                
                paths = info["paths"]
                error = getattr(result, "error", None)
                if error:
                    for fp in paths: db_update(cursor, fp, "ERROR", str(error)[:200], ""); stats["error"] += 1
                    continue
                
                text = ""
                resp = getattr(result, "response", None)
                if resp:
                    text = getattr(resp, "text", "")
                    if not text and getattr(resp, "candidates", None):
                        text = getattr(resp.candidates[0].content.parts[0], "text", "")
                
                if not text:
                    for fp in paths: db_update(cursor, fp, "ERROR", "Empty response", ""); stats["empty"] += 1
                    continue
                
                parsed = parse_json_safe(text)
                if parsed is None:
                    for fp in paths: db_update(cursor, fp, "ERROR", "JSON fail", ""); stats["parse_fail"] += 1
                    continue
                
                if isinstance(parsed, dict): parsed = [parsed]
                while len(parsed) < len(paths): parsed.append(parsed[-1] if parsed else {})
                
                for i, fp in enumerate(paths):
                    data = parsed[i]
                    ftext = data.get("full_text", "")
                    if not ftext:
                        db_update(cursor, fp, "ERROR", "No full_text", ""); stats["error"] += 1
                        continue
                    
                    data.update({"source_file": fp, "model_used": BATCH_MODEL, "parser_version": "batch_smart_v1.02", "job_id": job_id})
                    stem = result_stem(fp)
                    (RESULTS_DIR / f"{stem}.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                    (RESULTS_DIR / f"{stem}.txt").write_text(ftext, encoding="utf-8")
                    db_update(cursor, fp, "SUCCESS", "", str(RESULTS_DIR / f"{stem}.json"))
                    stats["ok"] += 1
            conn.commit()
        except Exception as e:
            log.error(f"❌ Ошибка извлечения {job_id}: {e}")
            
    conn.close()
    return stats

def main():
    ap = argparse.ArgumentParser()
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--submit", action="store_true")
    mode.add_argument("--status", action="store_true")
    mode.add_argument("--extract", action="store_true")
    mode.add_argument("--run", action="store_true")
    ap.add_argument("--limit", type=int, default=1000)
    ap.add_argument("--statuses", nargs="+", default=["pending","ERROR","TIMEOUT"])
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if args.status:
        meta = load_last_session()
        poll_session(meta, wait=False)
        return

    if args.extract:
        meta = load_last_session()
        stats = extract_session_results(meta)
        print(f"\nИтоги: OK:{stats['ok']} ERR:{stats['error']}\n")
        return

    csv_index = load_csv_index(CSV_PATH)
    conn = sqlite3.connect(str(DB_PATH))
    cursor = conn.cursor()
    placeholders = ",".join("?" * len(args.statuses))
    cursor.execute(f"SELECT file_path FROM {TABLE_NAME} WHERE status IN ({placeholders}) LIMIT ?", (list(args.statuses) + [args.limit]))
    pending = [r[0] for r in cursor.fetchall()]
    conn.close()

    if not pending: log.info("🎉 Очередь пуста!"); return
    
    # Фильтр готовых
    filtered = []
    for fp in pending:
        if not (RESULTS_DIR / f"{result_stem(fp)}.json").exists(): filtered.append(fp)
    if not filtered: log.info("🎉 Все готовы!"); return

    log.info(f"📋 Файлов: {len(filtered)}")
    groups = build_groups(filtered, csv_index)
    requests = []
    for i, g in enumerate(groups):
        req = build_request(g, i)
        if req: requests.append(req)

    session_id = submit_multi_batch(requests, API_KEYS, dry_run=args.dry_run)
    
    if args.run and session_id and not args.dry_run:
        meta = load_last_session()
        states = poll_session(meta, wait=True)
        if "JOB_STATE_SUCCEEDED" in states:
            stats = extract_session_results(meta)
            print(f"\nГотово: OK:{stats['ok']} ERR:{stats['error']}\n")

if __name__ == "__main__":
    main()
