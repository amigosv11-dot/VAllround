#!/usr/bin/env python3
"""
smart_parser_v11_6ppl.py — 6-Key Production Parser
════════════════════════════════════════════════════════════════════════════════

Архитектура:
  [CSV/SQLite queue] → upload_workers → active_queue → inference_workers
  → Neo4j JSON → parsing_v6.db + batch_queue.db

Управление ключами:
  Все 6 ключей описаны в API_KEYS, каждый можно включить/выключить 
  полем "enabled": True/False — без правки логики скрипта.

  key1 — Аккаунт 1 (Ноутбук)       free/paid, text+drawing
  key2 — Аккаунт 2 (ПК)            free/paid, text+drawing
  key3 — Аккаунт 3 (tvinarena23)   free/paid, text+drawing
  key4 — Аккаунт 1, Проект 2       free/paid, text+drawing
  key5 — Аккаунт 2, Проект 2       free/paid, text+drawing
  key6 — Аккаунт 2, Проект 2       free/paid, text+drawing

batch_queue.db — отдельная БД для управления батчами:
  Таблица batch_groups: группировка файлов по проекту/листам для batch API
  Таблица batch_jobs:   job_id + статус + file_map
  Позволяет запускать batch отдельно не мешая основному пайплайну.

free лимит на ключах 4500

Использование:
  python smart_parser_v11_final.py --limit 4500              # запуск
  python smart_parser_v11_final.py --limit 4500 --dry-run    # план
  python smart_parser_v11_final.py --keys-status             # статус ключей
  python smart_parser_v11_final.py --rpd-status              # квоты RPD
  python smart_parser_v11_final.py --rpd-reset               # сброс RPD
  python smart_parser_v11_final.py --batch-plan --limit 4500 # план батча 
  python smart_parser_v11_final.py --enable-key key2         # включить ключ
  python smart_parser_v11_final.py --disable-key key2        # выключить ключ
"""

import os, sys, json, time, random, signal, sqlite3, logging, argparse
import threading, hashlib, requests, concurrent.futures, csv
from queue import Queue, Empty, Full
from pathlib import Path
from datetime import datetime, timezone, timedelta
from collections import defaultdict
from dotenv import load_dotenv
from google import genai
from google.genai import types

try:
    import fitz; PYMUPDF = True
except ImportError:
    PYMUPDF = False

try:
    from cloud.quota_manager import QuotaManager
except ImportError:
    try:
        sys.path.append(os.path.join(os.getcwd(), "01.Парсинг"))
        from cloud.quota_manager import QuotaManager
    except ImportError:
        QuotaManager = None

# ════════════════════════════════════════════════════════════════════════════
# КОНФИГУРАЦИЯ
# ════════════════════════════════════════════════════════════════════════════

ENV_PATH = Path(__file__).parent / "01.Парсинг" / "cloud" / ".env"
load_dotenv(ENV_PATH)

TG_TOKEN   = os.getenv("TELEGRAM_MANAGER_TOKEN")
TG_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

# ─── 6 ключей ────────────────────────────────────────────────────────────────
# enabled=False → ключ полностью игнорируется без удаления из списка
# Чтобы включить/выключить: --enable-key id / --disable-key id
# или напрямую поменять поле enabled здесь
API_KEYS_CFG = [
    {
        "id":      "key1",
        "key":     os.getenv("GEMINI_API_KEY"),
        "name":    "Акк1 Ноутбук",
        "enabled": True,
    },
    {
        "id":      "key2",
        "key":     os.getenv("GEMINI_API_KEY_2"),
        "name":    "Акк2 (долг)",
        "enabled": True,   
    },
    {
        "id":      "key3",
        "key":     os.getenv("GEMINI_API_KEY_3"),
        "name":    "Акк3 tvinarena",
        "enabled": True,
    },
    {
        "id":      "key4",
        "key":     os.getenv("GEMINI_API_KEY_4"),   # Проект 2 на Акк1
        "name":    "Акк1 Проект2",
        "enabled": False,   # ← включить когда создан проект
    },
    {
        "id":      "key5",
        "key":     os.getenv("GEMINI_API_KEY_5"),   # Проект 2 на Акк2
        "name":    "Акк2 Проект2",
        "enabled": False,
    },
    {
        "id":      "key6",
        "key":     os.getenv("GEMINI_API_KEY_6"),   # Проект 2 на Акк2
        "name":    "Акк3 Проект3",
        "enabled": False,
    },
]

# Файл с переопределениями enabled (--enable-key / --disable-key)
KEY_OVERRIDES_FILE = Path(__file__).parent / "key_overrides.json"


def load_active_keys() -> list[dict]:
    """Возвращает только активные ключи с реальными значениями."""
    overrides = {}
    if KEY_OVERRIDES_FILE.exists():
        try:
            overrides = json.loads(KEY_OVERRIDES_FILE.read_text())
        except Exception:
            pass

    result = []
    for k in API_KEYS_CFG:
        enabled = overrides.get(k["id"], k["enabled"])
        if enabled and k.get("key"):
            result.append({**k, "enabled": True})
    return result


# ─── Паттерны чертежей ───────────────────────────────────────────────────────
DRAWING_PATTERNS = [
    ".E0", ".C0", ".M0", ".H0", ".P0", ".K0", ".L0", ".T0",
    "чертеж", "схема", "план", "разрез", "фасад",
    "КЖ", "кабельный журнал", "принципиальная", "монтажная",
    "_ЭМ", "_ЭС", "_АС", "_АР", "_КМ", "_КЖ",
]

def detect_doc_type(fp: str) -> str:
    name = os.path.basename(fp).lower()
    return "drawing" if any(p.lower() in name for p in DRAWING_PATTERNS) else "text"


# ─── Профили моделей ─────────────────────────────────────────────────────────
# Paid tier лимиты из документации
MODEL_PROFILES = {
    "flash":      {"model": "gemini-3.1-flash-lite-preview",         "rpm":    15, "rpd": 500,  "timeout": 300, "sleep": (4.0,6.0), "price_in": 1.25, "price_out":10.00, "workers":  3},
    "flash":      {"model": "gemini-2.5-flash",      "rpm": 1_800, "rpd": None, "timeout": 180, "sleep": (0.5,1.2), "price_in": 0.30, "price_out": 2.50, "workers": 15},
    "flash_v20":  {"model": "gemini-2.0-flash",      "rpm": 1_800, "rpd": None, "timeout": 180, "sleep": (0.5,1.2), "price_in": 0.10, "price_out": 0.40, "workers": 15},
    "flash_lite": {"model": "gemini-2.5-flash-lite",  "rpm": 2_000, "rpd": None, "timeout": 120, "sleep": (0.3,0.8), "price_in": 0.075,"price_out": 0.30, "workers": 20},
    "pro":        {"model": "gemini-2.5-pro",         "rpm":    15, "rpd": 500,  "timeout": 300, "sleep": (4.0,6.0), "price_in": 1.25, "price_out":10.00, "workers":  3},
}

# ─── Пути ────────────────────────────────────────────────────────────────────
PROJECT_ROOT    = Path(__file__).parent.resolve()
DB_PATH         = PROJECT_ROOT / "data" / "parsing_v6.db"
BATCH_DB_PATH   = PROJECT_ROOT / "data" / "batch_queue.db"   # отдельная БД для батчей
RPD_STATE_FILE  = PROJECT_ROOT / "rpd_state.json"
CSV_PATH        = Path(r"D:/VAllround_Labs2/latest_versions_full.csv")

if not DB_PATH.exists():
    _leg = Path(r"C:/Users/v.saltukov/Desktop/Parsing_KKS/New/parsing_v6.db")
    if _leg.exists():
        DB_PATH = _leg

TABLE_NAME = "parsing_history"

# ─── Константы ───────────────────────────────────────────────────────────────
DEFAULT_LIMIT           = 5_000
MIN_FULLTEXT_LENGTH     = 50
MAX_CHARS_FOR_FLASH     = 1_000_000
KEY_COOLDOWN_SEC        = 30
IMAGE_TEXT_THRESHOLD    = 500
DIRECT_UPLOAD_MAX_BYTES = 15 * 1024 * 1024
LOCAL_TEXT_HEAD         = 15_000
LOCAL_TEXT_TAIL         =  5_000
RPD_RESET_HOUR_UTC      = 8     # полночь PT = 08:00 UTC = 14:00 Дакка

# CSV колонки
C_PROJECT,C_TYPE,C_DESC,C_DATE,C_PATH,C_SHEETS,C_SIZE = 0,1,2,3,4,5,6


# ════════════════════════════════════════════════════════════════════════════
# ПРОМПТЫ
# ════════════════════════════════════════════════════════════════════════════

PROMPT_GRAPH = """\
Ты — эксперт по граф-БД АЭС (Neo4j). Извлеки ПОЛНЫЙ ГРАФ из документа.
Верни ТОЛЬКО валидный JSON, без текста вне JSON.

УЗЛЫ: Equipment|Cable|Room|Document|Zone|System|Panel|Sensor
РЁБРА: LOCATED_IN|CONNECTED_TO|FEEDS|CONTROLS|PART_OF|DOCUMENTED_IN

{
  "nodes":[{"id":"...","type":"...","kks":null,"label":"...",
            "properties":{"description":null,"voltage":null,"cable_spec":null,
                          "room":null,"axes":null,"elevation":null,"date":null}}],
  "edges":[{"from":"...","to":"...","type":"...","properties":{"length_m":null,"route":null,"note":null}}],
  "source_doc":{"id":"doc-...","type":"Document","kks":null,"label":"...",
                "properties":{"doc_number":null,"date":null,"doc_type":"other"}},
  "full_text":"полный текст без пропусков",
  "confidence":0.95,
  "graph_stats":{"nodes_count":0,"edges_count":0,"warnings":[]}
}
Правила: KKS→узел, кабель→Cable+2×CONNECTED_TO, помещение→Room+LOCATED_IN,
все KKS→DOCUMENTED_IN source_doc. full_text=ВЕСЬ текст. Неизвестное=null.
"""

PROMPT_GRAPH_WITH_LOCAL = """\
Ты — эксперт по граф-БД АЭС (Neo4j).
Текст из PDF (начало+конец, может быть неполным):
---
{local_text}
---
Оригинальный документ приложен. Восполни пробелы из него.
Верни ТОЛЬКО валидный JSON того же формата:
{{"nodes":[{{"id":"...","type":"...","kks":null,"label":"...",
  "properties":{{"description":null,"voltage":null,"cable_spec":null,
                "room":null,"axes":null,"elevation":null,"date":null}}}}],
  "edges":[{{"from":"...","to":"...","type":"...","properties":{{"length_m":null,"route":null,"note":null}}}}],
  "source_doc":{{"id":"doc-...","type":"Document","kks":null,"label":"...",
                 "properties":{{"doc_number":null,"date":null,"doc_type":"other"}}}},
  "full_text":"полный текст","confidence":0.95,
  "graph_stats":{{"nodes_count":0,"edges_count":0,"warnings":[]}}}}
"""


# ════════════════════════════════════════════════════════════════════════════
# ЛОГГЕР
# ════════════════════════════════════════════════════════════════════════════

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("parser_v11.log", encoding="utf-8"),
    ],
)
log = logging.getLogger("v11")


# ════════════════════════════════════════════════════════════════════════════
# УТИЛИТЫ
# ════════════════════════════════════════════════════════════════════════════

def send_tg(text: str) -> None:
    if not TG_TOKEN or not TG_CHAT_ID:
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
            json={"chat_id": TG_CHAT_ID, "text": f"🤖 [Parser v11]\n{text}"},
            timeout=5,
        )
    except Exception:
        pass

def file_hash6(fp: str) -> str:
    return hashlib.md5(fp.encode("utf-8")).hexdigest()[:6]

def result_stem(fp: str) -> str:
    return f"{Path(os.path.basename(fp)).stem}_{file_hash6(fp)}"

def clean_json(text: str) -> str:
    if not text: raise ValueError("Пустой ответ")
    t = text.strip()
    if t.startswith("```"):
        lines = t.split("\n")
        lines = lines[1:-1] if lines[-1].strip()=="```" else lines[1:]
        t = "\n".join(lines).strip()
    return t

def parse_json_safe(text: str) -> dict:
    try:
        d = json.loads(clean_json(text))
        if isinstance(d, list): return d[0] if d and isinstance(d[0],dict) else {}
        return d if isinstance(d,dict) else {}
    except Exception:
        return {}

def pymupdf_text(fp: str) -> str:
    if not PYMUPDF: return ""
    try:
        doc = fitz.open(fp)
        parts = [page.get_text() for page in doc]
        doc.close()
        return "\n".join(parts).strip()
    except Exception:
        return ""

def smart_truncate(text: str) -> str:
    total = LOCAL_TEXT_HEAD + LOCAL_TEXT_TAIL
    if len(text) <= total: return text
    return text[:LOCAL_TEXT_HEAD] + f"\n...[пропущено {len(text)-total:,}]...\n" + text[-LOCAL_TEXT_TAIL:]

def is_rpd_exhausted(exc: Exception) -> bool:
    s = str(exc).lower()
    return any(m in s for m in ["per_day","per-day","daily_limit","daily quota",
                                 "requests per day","quota_exceeded","day_limit"])

def next_reset_ts() -> float:
    now = datetime.now(timezone.utc)
    r = now.replace(hour=RPD_RESET_HOUR_UTC,minute=0,second=0,microsecond=0)
    if now >= r: r += timedelta(days=1)
    return r.timestamp()


# ════════════════════════════════════════════════════════════════════════════
# BATCH QUEUE DB — отдельная БД для управления батчами
# ════════════════════════════════════════════════════════════════════════════

def init_batch_db(path: Path) -> sqlite3.Connection:
    """
    Отдельная БД для планирования и отслеживания батчей.
    Не смешивается с parsing_v6.db.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS batch_groups (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            group_key    TEXT    NOT NULL,  -- project_code или hash группы
            file_paths   TEXT    NOT NULL,  -- JSON-список путей
            total_sheets INTEGER DEFAULT 0,
            n_files      INTEGER DEFAULT 0,
            strategy     TEXT    DEFAULT 'project', -- project / sheets / single
            status       TEXT    DEFAULT 'pending', -- pending/submitted/done/error
            job_id       TEXT,
            created_at   TEXT    DEFAULT (datetime('now')),
            updated_at   TEXT    DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_bg_status ON batch_groups(status);
        CREATE INDEX IF NOT EXISTS idx_bg_project ON batch_groups(group_key);

        CREATE TABLE IF NOT EXISTS batch_jobs (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id       TEXT    UNIQUE NOT NULL,
            model        TEXT    NOT NULL,
            api_key_id   TEXT    NOT NULL,
            n_requests   INTEGER DEFAULT 0,
            n_files      INTEGER DEFAULT 0,
            status       TEXT    DEFAULT 'PENDING',
            file_map     TEXT,               -- JSON: {custom_id → [file_paths]}
            submitted_at TEXT,
            completed_at TEXT,
            created_at   TEXT    DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_bj_status ON batch_jobs(status);
    """)
    conn.commit()
    log.info(f"📦 Batch DB: {path}")
    return conn


def build_batch_groups(
    file_paths: list[str],
    csv_path: Path,
    max_sheets_per_group: int = 20,
) -> list[dict]:
    """
    Группирует файлы для батча:
    - По проекту: все файлы одного ProjectCode в одну группу (если влезают)
    - По листам: если проект слишком большой — делим по MAX_SHEETS
    - Однолистовые: до 10 в группе

    Возвращает список групп для сохранения в batch_groups.
    """
    # Читаем CSV для получения project_code и sheets
    csv_index = {}
    if csv_path.exists():
        try:
            with open(csv_path, encoding="utf-8-sig") as f:
                for row in csv.reader(f):
                    if len(row) > C_PATH:
                        fp = row[C_PATH].strip()
                        try:    sheets = int(row[C_SHEETS]) if len(row) > C_SHEETS else 1
                        except: sheets = 1
                        try:    project = row[C_PROJECT].strip() if len(row) > C_PROJECT else ""
                        except: project = ""
                        try:    doc_type = row[C_TYPE].strip() if len(row) > C_TYPE else ""
                        except: doc_type = ""
                        if fp:
                            csv_index[fp.lower()] = {
                                "sheets": max(sheets,1),
                                "project": project,
                                "type": doc_type,
                            }
        except Exception as e:
            log.warning(f"CSV read: {e}")

    # Аннотируем файлы
    annotated = []
    for fp in file_paths:
        info = csv_index.get(fp.lower(), {})
        annotated.append({
            "path":    fp,
            "sheets":  info.get("sheets", 1),
            "project": info.get("project", "UNKNOWN"),
            "type":    info.get("type", ""),
        })

    # Группируем по проекту
    by_project = defaultdict(list)
    for item in annotated:
        by_project[item["project"]].append(item)

    # TYPE_ORDER — внутри проекта: сначала чертежи, потом спецификации
    TYPE_ORDER = {"ЛИСТ":0,"ЭСКИЗ":1,"СХЕМА":2,"ЧЕРТЕЖ":3,
                  "ВЕДОМОСТЬ":4,"СПЕЦИФИКАЦИЯ":5}

    groups = []
    for project, items in by_project.items():
        items.sort(key=lambda x: TYPE_ORDER.get(x["type"].upper(), 9))
        total_sheets = sum(i["sheets"] for i in items)

        if total_sheets <= max_sheets_per_group:
            # Весь проект в одну группу
            groups.append({
                "group_key":    project,
                "file_paths":   json.dumps([i["path"] for i in items]),
                "total_sheets": total_sheets,
                "n_files":      len(items),
                "strategy":     "project",
            })
        else:
            # Делим на части по листам
            current = []; cur_sheets = 0
            part_n = 0
            for item in items:
                if cur_sheets + item["sheets"] > max_sheets_per_group and current:
                    groups.append({
                        "group_key":    f"{project}_p{part_n}",
                        "file_paths":   json.dumps([i["path"] for i in current]),
                        "total_sheets": cur_sheets,
                        "n_files":      len(current),
                        "strategy":     "project_split",
                    })
                    current = []; cur_sheets = 0; part_n += 1
                current.append(item); cur_sheets += item["sheets"]
            if current:
                groups.append({
                    "group_key":    f"{project}_p{part_n}",
                    "file_paths":   json.dumps([i["path"] for i in current]),
                    "total_sheets": cur_sheets,
                    "n_files":      len(current),
                    "strategy":     "project_split",
                })

    # Статистика
    sizes = defaultdict(int)
    for g in groups: sizes[g["n_files"]] += 1
    log.info(
        f"📦 Batch план: {len(groups)} групп | "
        + " | ".join(f"{n}ф×{c}" for n,c in sorted(sizes.items()))
    )
    return groups


def save_batch_groups(batch_conn: sqlite3.Connection, groups: list[dict]) -> int:
    """Сохраняет группы в batch_queue.db. Возвращает кол-во сохранённых."""
    cursor = batch_conn.cursor()
    saved = 0
    for g in groups:
        cursor.execute("""
            INSERT INTO batch_groups
            (group_key, file_paths, total_sheets, n_files, strategy)
            VALUES (?,?,?,?,?)
        """, (g["group_key"], g["file_paths"],
              g["total_sheets"], g["n_files"], g["strategy"]))
        saved += 1
    batch_conn.commit()
    log.info(f"💾 Batch groups сохранено: {saved}")
    return saved


# ════════════════════════════════════════════════════════════════════════════
# RPD ТРЕКЕР
# ════════════════════════════════════════════════════════════════════════════

class RpdTracker:
    def __init__(self, state_file: Path):
        self._lock      = threading.Lock()
        self._file      = state_file
        self._counts:   dict[str,int]   = {}
        self._limits:   dict[str,int]   = {}
        self._reset_at: float           = next_reset_ts()
        self._load()

    def _k(self, key_id, model): return f"{key_id}:{model}"

    def register(self, key_id, model, rpd_limit) -> None:
        k = self._k(key_id, model)
        with self._lock:
            if k not in self._counts: self._counts[k] = 0
            self._limits[k] = rpd_limit or 0

    def consume(self, key_id, model) -> bool:
        k = self._k(key_id, model)
        with self._lock:
            self._check_reset()
            limit = self._limits.get(k, 0)
            count = self._counts.get(k, 0)
            if limit > 0 and count >= int(limit*0.90): return False
            self._counts[k] = count + 1
            new = self._counts[k]
            if limit > 0:
                soft = int(limit*0.90)
                rem  = soft - new
                if new % 50 == 0 or rem <= 20:
                    log.info(f"📊 RPD [{key_id}/{model.split('-')[-1]}]: {new}/{soft} осталось:{rem}")
            elif new % 100 == 0:
                log.info(f"📊 RPD [{key_id}/{model.split('-')[-1]}]: {new} (без лимита)")
            self._save()
            return True

    def is_exhausted(self, key_id, model) -> bool:
        k = self._k(key_id, model)
        with self._lock:
            self._check_reset()
            limit = self._limits.get(k, 0)
            return limit > 0 and self._counts.get(k,0) >= int(limit*0.90)

    def all_exhausted_for_model(self, model, key_ids) -> bool:
        with self._lock:
            self._check_reset()
            for kid in key_ids:
                k = self._k(kid, model)
                limit = self._limits.get(k, 0)
                if limit == 0: return False
                if self._counts.get(k,0) < int(limit*0.90): return False
            return True

    def status_table(self, key_ids) -> str:
        with self._lock:
            self._check_reset()
            h, m = divmod(int(self._reset_at - time.time()), 3600)
            lines = [f"  Сброс через: {h}ч {m//60}мин (08:00 UTC / 14:00 Дакка)\n"]
            lines.append(f"  {'Ключ':<8} {'Модель':<28} {'Использовано':>12} {'Лимит(90%)':>10} %")
            lines.append("  " + "─"*65)
            for k_str in sorted(self._counts.keys()):
                kid, model = k_str.split(":",1)
                if kid not in key_ids: continue
                count = self._counts[k_str]
                limit = self._limits.get(k_str, 0)
                if limit > 0:
                    soft = int(limit*0.90)
                    pct  = count/soft*100
                    bar  = "█"*min(int(pct/10),10)
                    lines.append(f"  {kid:<8} {model:<28} {count:>12,} {soft:>10,} {pct:>4.0f}% {bar}")
                else:
                    lines.append(f"  {kid:<8} {model:<28} {count:>12,} {'∞':>10}")
            return "\n".join(lines)

    def _check_reset(self):
        if time.time() >= self._reset_at:
            old = dict(self._counts)
            self._counts = {k:0 for k in self._counts}
            self._reset_at = next_reset_ts()
            log.info(f"🔄 RPD сброшен. Старые: {old}")
            send_tg("🔄 RPD сброшен (новые сутки PT)")
            self._save()

    def _save(self):
        try:
            self._file.write_text(json.dumps({
                "counts": self._counts, "reset_at": self._reset_at,
            }, indent=2), encoding="utf-8")
        except Exception: pass

    def _load(self):
        if not self._file.exists(): return
        try:
            s = json.loads(self._file.read_text())
            if s.get("reset_at",0) > time.time():
                self._reset_at = s["reset_at"]
                self._counts   = s.get("counts", {})
                log.info(f"📂 RPD state: {sum(self._counts.values())} запросов")
        except Exception: pass


# ════════════════════════════════════════════════════════════════════════════
# MODEL ROUTER
# ════════════════════════════════════════════════════════════════════════════

class ModelRouter:
    """
    Обходит MODEL_PROFILES в порядке: flash → flash_v20 → flash_lite
    При RPD (для pro) — переходит дальше.
    """

    # Порядок обхода — начинаем с лучшего flash
    CHAIN = ["flash", "flash_v20", "flash_lite"]
    IMAGE_MODEL = "gemini-2.5-flash-image"

    def __init__(self, start_mode: str, rpd: RpdTracker):
        self._lock     = threading.Lock()
        self._rpd      = rpd
        try:
            self._idx  = self.CHAIN.index(start_mode)
        except ValueError:
            self._idx  = 0
        self._img_ok   = True
        log.info(f"🚦 ModelRouter: {MODEL_PROFILES[self.CHAIN[self._idx]]['model']}")

    def get_model(self, doc_type: str, local_text_len: int, key_id: str) -> str:
        with self._lock:
            if doc_type == "drawing" and local_text_len < IMAGE_TEXT_THRESHOLD and self._img_ok:
                return self.IMAGE_MODEL
            return MODEL_PROFILES[self.CHAIN[self._idx]]["model"]

    def get_profile(self) -> dict:
        with self._lock:
            return MODEL_PROFILES[self.CHAIN[self._idx]]

    def is_image(self, name: str) -> bool:
        return "image" in name.lower()

    def downgrade_image(self):
        with self._lock:
            if self._img_ok:
                self._img_ok = False
                msg = f"📉 Image RPD → {MODEL_PROFILES[self.CHAIN[self._idx]]['model']}"
                log.warning(msg); send_tg(msg)

    def downgrade(self) -> str | None:
        with self._lock:
            if self._idx + 1 < len(self.CHAIN):
                old = self.CHAIN[self._idx]
                self._idx += 1
                new = self.CHAIN[self._idx]
                msg = f"📉 RPD: {old} → {new}"
                log.warning(msg); send_tg(msg)
                return MODEL_PROFILES[new]["model"]
            return None

    def status(self) -> str:
        with self._lock:
            m = MODEL_PROFILES[self.CHAIN[self._idx]]["model"]
            img = self.IMAGE_MODEL if self._img_ok else "off"
            return f"{m} | image:{img}"


# ════════════════════════════════════════════════════════════════════════════
# RATE LIMITER
# ════════════════════════════════════════════════════════════════════════════

class RateLimiter:
    def __init__(self, key_ids: list[str], rpm: int):
        self._interval  = 60.0/rpm if rpm > 0 else 0.01
        self._locks     = {k: threading.Lock() for k in key_ids}
        self._last      = {k: 0.0 for k in key_ids}
        self._cooldowns = {k: 0.0 for k in key_ids}

    def update_rpm(self, rpm: int):
        self._interval = 60.0/rpm if rpm > 0 else 0.01

    def wait(self, key_id: str):
        lock = self._locks.get(key_id)
        if not lock: return
        with lock: cs = max(0.0, self._cooldowns[key_id] - time.time())
        if cs > 0: log.warning(f"🕐 [{key_id}] cooldown {cs:.0f}s"); time.sleep(cs)
        with lock: iv = max(0.0, self._interval - (time.time() - self._last[key_id]))
        if iv > 0: time.sleep(iv)
        with lock: self._last[key_id] = time.time()

    def set_cooldown(self, key_id: str, sec: int = KEY_COOLDOWN_SEC):
        lock = self._locks.get(key_id)
        if lock:
            with lock:
                self._cooldowns[key_id] = time.time() + sec
                log.warning(f"⏸ [{key_id}] cooldown {sec}s")

    def in_cooldown(self, key_id: str) -> bool:
        lock = self._locks.get(key_id)
        if lock:
            with lock: return time.time() < self._cooldowns[key_id]
        return False


# ════════════════════════════════════════════════════════════════════════════
# CLIENT POOL
# ════════════════════════════════════════════════════════════════════════════

class ClientPool:
    def __init__(self, keys: list[dict]):
        self._clients = []
        self._ids     = []
        self._rr      = 0
        self._lock    = threading.Lock()
        for k in keys:
            self._clients.append(genai.Client(api_key=k["key"]))
            self._ids.append(k["id"])
            log.info(f"🔑 {k['name']} ({k['id']})")

    def round_robin(self, rl: RateLimiter) -> tuple:
        with self._lock:
            n = len(self._clients)
            for _ in range(n):
                idx = self._rr % n; self._rr += 1
                kid = self._ids[idx]
                if not rl.in_cooldown(kid):
                    return self._clients[idx], kid
            idx = self._rr % n; self._rr += 1
            return self._clients[idx%n], self._ids[idx%n]

    def __len__(self): return len(self._clients)


# ════════════════════════════════════════════════════════════════════════════
# SESSION COUNTER
# ════════════════════════════════════════════════════════════════════════════

class Counter:
    def __init__(self, limit: int, total: int):
        self.limit   = limit; self.total    = total
        self.ok      = 0;     self.errors   = 0
        self.tokens  = 0;     self.text_n   = 0
        self.draw_n  = 0;     self.direct_n = 0
        self.consec_err = 0;  self.consec_429 = 0
        self._done   = 0;     self._models: dict[str,int] = {}
        self._lock   = threading.Lock()

    def inc(self, is_err=False, tok=0, doc_type="text", direct=False, model="") -> int:
        with self._lock:
            self._done += 1
            if is_err: self.errors += 1; self.consec_err += 1
            else:      self.ok += 1;     self.consec_err = 0
            self.tokens += tok
            if doc_type == "drawing": self.draw_n += 1
            else:                     self.text_n += 1
            if direct: self.direct_n += 1
            if model:  self._models[model] = self._models.get(model,0)+1
            return self.ok

    def mark429(self) -> int:
        with self._lock: self.consec_429 += 1; return self.consec_429
    def reset429(self):
        with self._lock: self.consec_429 = 0
    def done(self) -> bool:
        with self._lock:
            return self._done>=self.total or self.ok>=self.limit or self.consec_err>=20
    def stats(self) -> dict:
        with self._lock:
            return {"ok":self.ok,"errors":self.errors,"tokens":self.tokens,
                    "text":self.text_n,"draw":self.draw_n,"direct":self.direct_n,
                    "models":dict(self._models)}


# ════════════════════════════════════════════════════════════════════════════
# UPLOAD WORKER
# ════════════════════════════════════════════════════════════════════════════

def upload_worker(upload_q, active_q, pool, rl, counter, wid, stop, profile_fn):
    tag = f"[U{wid}]"
    while not stop.is_set():
        try: fp = upload_q.get(timeout=1)
        except Empty: continue

        dt = detect_doc_type(fp)
        if not os.path.exists(fp):
            active_q.put(("error", fp, None, None, None, "Not found", dt)); continue
        sz = os.path.getsize(fp)
        if sz == 0:
            active_q.put(("error", fp, None, None, None, "Empty 0B", dt)); continue

        txt = pymupdf_text(fp)
        prof = profile_fn()

        if len(txt) > MAX_CHARS_FOR_FLASH and "flash" in prof["model"].lower():
            active_q.put(("error", fp, None, None, None, "Too large", dt)); continue

        client, kid = pool.round_robin(rl)

        if sz < DIRECT_UPLOAD_MAX_BYTES:
            try:
                data = open(fp,"rb").read()
                item = ("direct", fp, data, client, kid, txt, dt)
                while not stop.is_set():
                    try: active_q.put(item, timeout=1); break
                    except Full: continue
                log.debug(f"⚡ {tag} {os.path.basename(fp)} → {kid}")
                continue
            except Exception as e:
                log.warning(f"⚠️ {tag} direct read: {e}")

        uploaded = None
        for attempt in range(3):
            try:
                uploaded = client.files.upload(file=fp)
                time.sleep(random.uniform(0.1,0.3)); break
            except Exception as e:
                time.sleep(5*(attempt+1))
        if uploaded:
            item = ("ready", fp, uploaded, client, kid, txt, dt)
            while not stop.is_set():
                try: active_q.put(item, timeout=1); break
                except Full: continue
        else:
            active_q.put(("error", fp, None, None, None, "Upload failed 3x", dt))
    log.debug(f"{tag} done")


# ════════════════════════════════════════════════════════════════════════════
# INFERENCE WORKER
# ════════════════════════════════════════════════════════════════════════════

def inference_worker(active_q, result_q, upload_q, results_dir,
                     router, rpd, rl, counter, pool, qm, wid, stop):
    tag = f"[I{wid:02d}]"
    active_keys = [k["id"] for k in load_active_keys()]

    while not stop.is_set():
        try: item = active_q.get(timeout=1)
        except Empty: continue

        msg, fp, p2, up_cl, up_kid, p5, dt = (item + (None,))[:7] if len(item)<7 else item
        local = p5 if isinstance(p5,str) else ""
        base  = os.path.basename(fp)

        if msg == "error":
            result_q.put(("db", fp, "ERROR", p5 or "upload error", ""))
            counter.inc(is_err=True, doc_type=dt); continue

        is_direct     = (msg == "direct")
        uploaded_file = None if is_direct else p2
        pdf_bytes     = p2   if is_direct else None
        client        = up_cl; key_id = up_kid

        eff_model  = router.get_model(dt, len(local), key_id)
        is_img     = router.is_image(eff_model)
        prof       = router.get_profile()
        api_to     = prof.get("timeout", 180)
        sleep_r    = prof.get("sleep", (0.5, 1.2))

        try:
            # RPD проверка ДО запроса
            if not rpd.consume(key_id, eff_model):
                log.warning(f"🛑 {tag} RPD 90% [{key_id}/{eff_model}]")
                upload_q.put(fp); _cleanup(uploaded_file, client); continue

            # Ждём ACTIVE для File API
            if not is_direct:
                ok = False; ws = 2
                for i in range(90):
                    try:
                        st = client.files.get(name=uploaded_file.name)
                        if st.state.name in ("ACTIVE","COMPLETED"): ok=True; break
                        if st.state.name == "FAILED": raise ValueError("File FAILED")
                    except Exception: pass
                    time.sleep(ws)
                    if i > 5: ws = min(5, ws+0.5)
                if not ok:
                    _cleanup(uploaded_file, client); upload_q.put(fp); continue

            rl.wait(key_id)

            has_local = len(local) > MIN_FULLTEXT_LENGTH
            if has_local:
                safe   = smart_truncate(local).replace("{","{{").replace("}","}}")
                prompt = PROMPT_GRAPH_WITH_LOCAL.format(local_text=safe)
            else:
                prompt = PROMPT_GRAPH

            log.info(f"🧠 {tag} {base} | {eff_model.split('gemini-')[1]} | {key_id} | {'⚡' if is_direct else '📤'}")

            response = None; last_err = None
            for attempt in range(2):
                try:
                    contents = (
                        [types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"), prompt]
                        if is_direct else [uploaded_file, prompt]
                    )
                    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
                        fut = ex.submit(client.models.generate_content,
                                        model=eff_model, contents=contents,
                                        config=types.GenerateContentConfig(
                                            response_mime_type="application/json", temperature=0))
                        try:
                            response = fut.result(timeout=api_to)
                        except concurrent.futures.TimeoutError:
                            fut.cancel(); raise TimeoutError(f"Завис {api_to}s")
                    break
                except TimeoutError as e:
                    last_err = e
                    if attempt == 0: time.sleep(15); continue
                    raise
                except Exception as e:
                    last_err = e
                    if any(c in str(e) for c in ["500","503","DEADLINE","UNAVAILABLE"]):
                        time.sleep(10*(attempt+1)); continue
                    raise

            if not response: raise last_err or ValueError("No response")
            if not response.text: raise ValueError("Empty response.text")

            data = parse_json_safe(response.text)
            ft   = data.get("full_text","")
            if not ft: raise ValueError("JSON без full_text")
            if len(ft) < MIN_FULLTEXT_LENGTH:
                data["confidence"] = min(data.get("confidence",0), 0.3)

            data.update({"source_file":fp,"parsed_at":datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
                         "model_used":eff_model,"parser_version":"v11","doc_type":dt,
                         "key_used":key_id,"direct_upload":is_direct})

            stem     = result_stem(fp)
            rj = results_dir/f"{stem}.json"; rt = results_dir/f"{stem}.txt"
            rj.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf-8")
            rt.write_text(ft,encoding="utf-8")

            tok = 0
            if hasattr(response,"usage_metadata") and response.usage_metadata:
                tok = getattr(response.usage_metadata,"total_token_count",0) or 5_000
            if tok == 0: tok = 5_000

            result_q.put(("db", fp, "SUCCESS", "", str(rj)))
            counter.reset429()
            n = counter.inc(tok=tok, doc_type=dt, direct=is_direct, model=eff_model)
            gs = data.get("graph_stats",{})
            log.info(f"✅ {tag} [{n}/{counter.limit}] {base} | N:{gs.get('nodes_count',0)} E:{gs.get('edges_count',0)} | {tok}tok")
            time.sleep(random.uniform(*sleep_r))

        except Exception as e:
            en = type(e).__name__; es = str(e)
            if isinstance(e, TimeoutError):
                log.warning(f"⏱ {tag} Timeout [{base}]"); upload_q.put(fp)
            elif "ResourceExhausted" in en or "429" in es:
                if is_rpd_exhausted(e):
                    if is_img: router.downgrade_image()
                    else:
                        nm = router.downgrade()
                        if nm is None:
                            result_q.put(("alert","🛑 Все модели RPD")); result_q.put("PANIC_STOP")
                    upload_q.put(fp)
                else:
                    c429 = counter.mark429()
                    rl.set_cooldown(key_id, KEY_COOLDOWN_SEC)
                    if c429 >= len(active_keys)*3:
                        result_q.put(("alert",f"🛑 429 шторм ×{c429}")); result_q.put("PANIC_STOP")
                    upload_q.put(fp)
            elif "400" in es and "token" in es.lower():
                result_q.put(("db",fp,"ERROR","Token limit","")); counter.inc(is_err=True,doc_type=dt)
            else:
                log.error(f"❌ {tag} {base}: {en}: {es[:150]}")
                result_q.put(("db",fp,"ERROR",f"{en}:{es[:150]}","")); counter.inc(is_err=True,doc_type=dt)
        finally:
            if not is_direct: _cleanup(uploaded_file, up_cl)
    log.debug(f"{tag} done")


def _cleanup(uf, client):
    if uf and client:
        try: client.files.delete(name=uf.name)
        except Exception: pass


# ════════════════════════════════════════════════════════════════════════════
# MONITOR
# ════════════════════════════════════════════════════════════════════════════

def monitor_thread(result_q, active_q, upload_q, total, start_t, dur_min,
                   counter, rpd, router, stop):
    conn = sqlite3.connect(str(DB_PATH)); cur = conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL;")
    proc=0; errs=0; batch=0; last_commit=time.time(); last_tg=time.time(); last_hb=time.time()

    while True:
        if dur_min > 0 and (time.time()-start_t) > dur_min*60:
            send_tg(f"⏰ Таймер {dur_min}мин"); stop.set()

        try: msg = result_q.get(timeout=10)
        except Empty:
            if batch > 0: conn.commit(); batch=0
            now = time.time()
            if now-last_hb > 120:
                el = (now-start_t)/60; s = counter.stats()
                spd = s["ok"]/el if el>0 else 0
                log.info(f"💓 {el:.1f}мин | ok:{s['ok']} err:{s['errors']} | "
                         f"{spd:.1f}ф/мин | aq:{active_q.qsize()} uq:{upload_q.qsize()}"
                         f"\n  🚦 {router.status()}")
                last_hb = now
            continue

        if msg == "STOP":
            if batch>0: conn.commit(); break
        if msg == "PANIC_STOP":
            if batch>0: conn.commit(); stop.set(); break

        if msg[0] == "db":
            _, fp, status, em, jp = msg
            try:
                cur.execute(f"UPDATE {TABLE_NAME} SET status=?,error_message=?,"
                            f"parser_version='v11',json_output_path=?,last_scanned=? WHERE file_path=?",
                            (status,em,str(jp),time.strftime("%Y-%m-%d %H:%M:%S"),fp))
                if cur.rowcount==0: log.warning(f"⚠️ БД не нашёл: {fp}")
                batch+=1; proc+=1
                if status=="ERROR": errs+=1
                if batch>=20 or (time.time()-last_commit)>30:
                    conn.commit(); batch=0; last_commit=time.time()
                now=time.time()
                if proc%100==0 or (now-last_tg)>300:
                    el=now-start_t; spd=proc/(el/60) if el>0 else 0
                    pct=round(proc/total*100,1) if total else 0
                    eta=round((total-proc)/spd) if spd>0 else "?"
                    s=counter.stats()
                    mdl=" | ".join(f"{m.split('gemini-')[1]}:{c}" for m,c in sorted(s["models"].items(),key=lambda x:-x[1]))
                    txt=(f"📊 {proc}/{total} ({pct}%) err:{errs}\n"
                         f"⚡ {spd:.1f}ф/мин | ETA:{eta}м\n"
                         f"🚦 {router.status()}\n🤖 {mdl}")
                    log.info(f"📊 {proc}/{total} ({pct}%) | err:{errs} | {spd:.1f}ф/мин | ETA:{eta}м")
                    send_tg(txt); last_tg=now
            except Exception as ex: log.error(f"⚠️ БД: {ex}")
        elif msg[0]=="alert": send_tg(msg[1])

    conn.close(); log.info(f"📊 Monitor: {proc} записей, {errs} ошибок")


# ════════════════════════════════════════════════════════════════════════════
# MAIN
# ════════════════════════════════════════════════════════════════════════════

def main():
    ap = argparse.ArgumentParser(description="Parser v11 Final — 6 Keys")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--run",          action="store_true", help="Запустить парсинг (дефолт)")
    mode.add_argument("--keys-status",  action="store_true", help="Статус всех ключей")
    mode.add_argument("--rpd-status",   action="store_true", help="Статус RPD квот")
    mode.add_argument("--rpd-reset",    action="store_true", help="Сброс RPD счётчиков")
    mode.add_argument("--batch-plan",   action="store_true", help="Составить план батча и сохранить в batch_queue.db")
    mode.add_argument("--enable-key",   type=str, metavar="KEY_ID", help="Включить ключ")
    mode.add_argument("--disable-key",  type=str, metavar="KEY_ID", help="Выключить ключ")

    ap.add_argument("--mode",     choices=list(MODEL_PROFILES), default="flash")
    ap.add_argument("--limit",    type=int,  default=DEFAULT_LIMIT)
    ap.add_argument("--statuses", nargs="+", default=["pending","ERROR","TIMEOUT"])
    ap.add_argument("--duration", type=int,  default=0)
    ap.add_argument("--pattern",  type=str,  default=None)
    ap.add_argument("--reset-db", action="store_true")
    ap.add_argument("--dry-run",  action="store_true")
    ap.add_argument("--csv",      type=str,  default=str(CSV_PATH))
    args = ap.parse_args()

    csv_path = Path(args.csv)

    # ── --enable-key / --disable-key ──────────────────────────────────────────
    if args.enable_key or args.disable_key:
        overrides = {}
        if KEY_OVERRIDES_FILE.exists():
            try: overrides = json.loads(KEY_OVERRIDES_FILE.read_text())
            except Exception: pass
        if args.enable_key:
            overrides[args.enable_key] = True
            print(f"✅ Ключ {args.enable_key} ВКЛЮЧЁН")
        if args.disable_key:
            overrides[args.disable_key] = False
            print(f"🔴 Ключ {args.disable_key} ОТКЛЮЧЁН")
        KEY_OVERRIDES_FILE.write_text(json.dumps(overrides, indent=2))
        return

    # ── --keys-status ─────────────────────────────────────────────────────────
    if args.keys_status:
        overrides = {}
        if KEY_OVERRIDES_FILE.exists():
            try: overrides = json.loads(KEY_OVERRIDES_FILE.read_text())
            except Exception: pass
        print(f"\n{'='*60}\n  СТАТУС КЛЮЧЕЙ\n{'='*60}")
        for k in API_KEYS_CFG:
            enabled  = overrides.get(k["id"], k["enabled"])
            has_key  = bool(k.get("key"))
            icon     = "✅" if enabled and has_key else ("🔴" if not enabled else "⚠️ нет ключа")
            print(f"  {k['id']:<8} {k['name']:<25} {icon}")
        active = load_active_keys()
        print(f"\n  Активных: {len(active)} | Отключённых: {len(API_KEYS_CFG)-len(active)}")
        print(f"{'='*60}\n")
        return

    # ── Загружаем активные ключи ──────────────────────────────────────────────
    API_KEYS = load_active_keys()
    if not API_KEYS:
        log.error("❌ Нет активных ключей! Проверьте .env и key_overrides.json")
        sys.exit(1)

    # ── RPD трекер ────────────────────────────────────────────────────────────
    rpd = RpdTracker(RPD_STATE_FILE)
    prof_cfg = MODEL_PROFILES[args.mode]
    for k in API_KEYS:
        for mode_name, mc in MODEL_PROFILES.items():
            rpd.register(k["id"], mc["model"], mc["rpd"])
        rpd.register(k["id"], ModelRouter.IMAGE_MODEL, 500)

    key_ids = [k["id"] for k in API_KEYS]

    # ── --rpd-status ──────────────────────────────────────────────────────────
    if args.rpd_status:
        print(f"\n{'='*70}\n  RPD СТАТУС\n{'='*70}")
        print(rpd.status_table(key_ids))
        print(f"{'='*70}\n")
        return

    # ── --rpd-reset ───────────────────────────────────────────────────────────
    if args.rpd_reset:
        RPD_STATE_FILE.unlink(missing_ok=True)
        print("✅ RPD счётчики сброшены")
        return

    # ── --batch-plan ──────────────────────────────────────────────────────────
    if args.batch_plan:
        conn   = sqlite3.connect(str(DB_PATH))
        cursor = conn.cursor()
        ph     = ",".join("?"*len(args.statuses))
        cursor.execute(f"SELECT file_path FROM {TABLE_NAME} WHERE status IN ({ph})", args.statuses)
        pending = [r[0] for r in cursor.fetchall()][:args.limit]
        conn.close()

        if not pending:
            print("🎉 Очередь пуста!"); return

        groups     = build_batch_groups(pending, csv_path)
        batch_conn = init_batch_db(BATCH_DB_PATH)
        saved      = save_batch_groups(batch_conn, groups)
        batch_conn.close()

        # Статистика
        total_req = len(groups)
        total_f   = sum(len(json.loads(g["file_paths"])) for g in groups)
        print(f"""
{'='*55}
  BATCH ПЛАН сохранён в {BATCH_DB_PATH}
{'='*55}
  Файлов:   {total_f:,}
  Групп:    {total_req:,} (запросов в батче)
  Экономия: {total_f-total_req:,} запросов ({(1-total_req/total_f)*100:.0f}%)
  Команда:  python batch_smart.py --submit --limit {args.limit}
{'='*55}
""")
        return

    # ── ПАРСИНГ ───────────────────────────────────────────────────────────────
    prof     = MODEL_PROFILES[args.mode]
    n_inf    = prof["workers"] * len(API_KEYS)
    n_upl    = max(2, len(API_KEYS))
    rpm      = prof["rpm"]

    results_dir = PROJECT_ROOT / "results" / args.mode
    results_dir.mkdir(parents=True, exist_ok=True)
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)

    log.info(f"{'='*60}")
    log.info(f"  Parser v11 Final | {args.mode} | {len(API_KEYS)} ключей")
    log.info(f"{'='*60}")
    log.info(f"  Воркеров: U={n_upl} I={n_inf} | RPM/ключ={rpm} | Всего={rpm*len(API_KEYS)}/мин")

    # Загружаем очередь
    conn   = sqlite3.connect(str(DB_PATH))
    cursor = conn.cursor()
    if args.reset_db:
        cursor.execute(f"UPDATE {TABLE_NAME} SET status='pending',error_message=NULL WHERE status!='pending'")
        conn.commit()
    ph = ",".join("?"*len(args.statuses))
    q  = f"SELECT file_path FROM {TABLE_NAME} WHERE status IN ({ph})"
    p  = list(args.statuses)
    if args.pattern: q += " AND file_path LIKE ?"; p.append(args.pattern)
    cursor.execute(q, p)
    pending = [r[0] for r in cursor.fetchall()]
    conn.close()

    if not pending: log.info("🎉 Очередь пуста!"); sys.exit(0)
    if len(pending) > args.limit: pending = pending[:args.limit]

    # Пропуск готовых
    filtered = []; skipped = 0
    for fp in pending:
        rj = results_dir/f"{result_stem(fp)}.json"
        if rj.exists():
            try:
                ex = json.loads(rj.read_text())
                if ex.get("full_text") and len(ex["full_text"])>100: skipped+=1; continue
            except Exception: pass
        filtered.append(fp)
    if skipped: log.info(f"⏭️ Пропущено: {skipped}")

    total = len(filtered)
    if not total: log.info("🎉 Все готовы!"); sys.exit(0)

    dc = sum(1 for fp in filtered if detect_doc_type(fp)=="drawing")
    tc = total - dc
    log.info(f"📋 К обработке: {total:,} | 📄 {tc} | 🖼 {dc}")

    if args.dry_run:
        print(f"\nDRY RUN v11 Final\nФайлов: {total} | Ключей: {len(API_KEYS)} | Воркеров: {n_inf}")
        print(f"Модель: {prof['model']} | ETA: ~{total/min(n_inf*10, rpm*len(API_KEYS)):.0f} мин")
        for fp in filtered[:5]:
            sz = os.path.getsize(fp) if os.path.exists(fp) else 0
            print(f"  {detect_doc_type(fp):7} {'⚡' if sz<DIRECT_UPLOAD_MAX_BYTES else '📤'} {os.path.basename(fp)} ({sz//1024}KB)")
        return

    # Init
    stop   = threading.Event()
    def _sig(s,f): log.warning("⚠️ Shutdown"); stop.set()
    signal.signal(signal.SIGINT, _sig)
    try: signal.signal(signal.SIGTERM, _sig)
    except (OSError, ValueError): pass

    pool         = ClientPool(API_KEYS)
    rl           = RateLimiter(key_ids, rpm)
    counter      = Counter(args.limit, total)
    model_router = ModelRouter(args.mode, rpd)
    qm           = QuotaManager() if QuotaManager else None

    upload_q = Queue()
    active_q = Queue(maxsize=n_inf*4)
    result_q = Queue()
    for fp in filtered: upload_q.put(fp)

    start_t = time.time()
    start_msg = (f"🚀 v11 Final | {args.mode}\n"
                 f"{len(API_KEYS)} ключей | {n_upl}U/{n_inf}I\n"
                 f"Файлов: {total} (📄{tc}/🖼{dc})\n"
                 f"RPM: {rpm*len(API_KEYS):,}/мин")
    log.info(start_msg.replace("\n"," | ")); send_tg(start_msg)

    threads = []
    mon = threading.Thread(
        target=monitor_thread,
        args=(result_q,active_q,upload_q,total,start_t,args.duration,
              counter,rpd,model_router,stop), daemon=True)
    mon.start()

    for i in range(n_upl):
        t = threading.Thread(target=upload_worker,
            args=(upload_q,active_q,pool,rl,counter,i+1,stop,model_router.get_profile))
        t.start(); threads.append(("U",t))

    for i in range(n_inf):
        t = threading.Thread(target=inference_worker,
            args=(active_q,result_q,upload_q,results_dir,
                  model_router,rpd,rl,counter,pool,qm,i+1,stop))
        t.start(); threads.append(("I",t))

    log.info(f"🟢 {len(threads)} потоков запущено")

    try:
        while not stop.is_set():
            if counter.done(): log.info("🏁 Готово."); break
            time.sleep(1)
    except KeyboardInterrupt:
        log.warning("🛑 KeyboardInterrupt")

    stop.set()
    for role,t in threads:
        t.join(timeout=120 if role=="I" else 10)
        if t.is_alive(): log.warning(f"⚠️ {role} не завершился")

    elapsed = time.time()-start_t; s = counter.stats()
    speed   = s["ok"]/(elapsed/60) if elapsed>0 else 0
    mdl_summary = "\n".join(f"  {m}: {c}" for m,c in sorted(s["models"].items(),key=lambda x:-x[1]))
    final_msg = (f"🏁 v11 Final\n✅ {s['ok']} | ❌ {s['errors']}\n"
                 f"⏱ {elapsed/60:.1f}мин | {speed:.1f}ф/мин\n"
                 f"🔢 {s['tokens']:,} токенов\n"
                 f"🤖 Модели:\n{mdl_summary}\n"
                 f"🚦 {model_router.status()}")
    result_q.put(("alert",final_msg[:3000])); result_q.put("STOP")
    mon.join(timeout=30); log.info(final_msg)


if __name__ == "__main__":
    main()