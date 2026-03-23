#!/usr/bin/env python3
# smart_parser_v12_free.py - 6-Key FREE TIER Parser + Cascade + Batch Grouping
#
# Логика:
#   1. Парсим latest_versions.txt -> пути PDF + тип документа
#   2. Маппим UNC -> Google Drive
#   3. ГРУППИРОВКА: MB00*/S00*/V00*/ЛИСТ по RPR -> до 30 файлов на 1 запрос
#   4. Каскад: 429 -> следующий ключ -> круг 6 ключей -> модель ниже
#   5. Результаты -> Desktop/Parsing_Results_v12
#
#   python smart_parser_v12(16ppl).py --limit 1000
#   python smart_parser_v12(16ppl).py --dry-run --limit 1000
#   python smart_parser_v12(16ppl).py --recon

import os, sys, json, time, re, random, signal, logging, argparse
import threading, hashlib, requests, concurrent.futures
from queue import Queue, Empty
from pathlib import Path
from datetime import datetime
from collections import defaultdict, Counter
from dotenv import load_dotenv
from google import genai
from google.genai import types

# ═══════════════════════════════════════════════════════════════════════
# КОНФИГУРАЦИЯ
# ═══════════════════════════════════════════════════════════════════════

for p in [
    Path(__file__).parent / ".env",
    Path(__file__).parent / "cloud" / ".env",
    Path(__file__).parent.parent / ".env",
]:
    if p.exists():
        load_dotenv(p)

TG_TOKEN   = os.getenv("TELEGRAM_ALLROUND_TOKEN")
TG_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

# ─── 6 FREE TIER ключей ──────────────────────────────────────────────
API_KEYS = [
    {"id": "home1",  "key": "AIzaSyAh3KmMVBzoLn8y2525QDCh1_jwiJQEGFs", "acc": "Home-work1"},
    {"id": "home2",  "key": "AIzaSyA_7lacwEi92kjmxURXuIpgAOL1G1SaoVA", "acc": "Home-work1"},
    {"id": "work1",  "key": "AIzaSyDSDfZ1ByEft-LwylGOy7MoAvulAecEtD8", "acc": "Work-reserve"},
    {"id": "work2",  "key": "AIzaSyDbrMb9g9mrcjW3GA_Ipt0nf6TyzmSuN0I", "acc": "Work-reserve"},
    {"id": "proj1",  "key": "AIzaSyAcrbw1jCyy0xzixrK5RyWKz_dNjJbLQOY", "acc": "Work2"},
    {"id": "proj2",  "key": "AIzaSyDX83hPoBSQFu7hsDqXxDr4y_r0smJaCqI", "acc": "Work2"},
]

# ─── Маппинг путей ────────────────────────────────────────────────────
PATH_MAP_FROM = r"\\192.168.144.15\Archive"
PATH_MAP_TO   = r"G:\Мой диск\Архив РД"

# ─── Иерархия моделей (Free Tier) ────────────────────────────────────
MODEL_HIERARCHY = [
    "gemini-2.0-flash",
    "gemini-1.5-flash",
    "gemini-2.0-flash-lite-preview-02-05",
    "gemini-1.5-pro",
    "gemini-1.5-flash-8b",
]

# Устаревшие/удалённые модели (в архив):
# - "gemini-pro-vision"
# - "gemini-1.0-pro"
# - "gemini-pro" (v1.0)
# - "gemini-1.5-pro-vision-latest"

# ─── Батч-группировка ─────────────────────────────────────────────────
BATCH_SIZE        = 30          # макс файлов в батче
BATCH_PATTERNS    = re.compile(r'(MB\d{4}|S\d{4}|V\d{4})', re.IGNORECASE)
BATCH_MAX_BYTES   = 100 * 1024 * 1024   # 100 МБ совокупный размер батча

# ─── Пути ─────────────────────────────────────────────────────────────
VERSIONS_TXT  = Path(__file__).parent / "latest_versions.txt"
RESULTS_DIR   = Path(r"C:\Users\Владимир\Desktop\Parsing_Results_v12")
STATS_FILE    = RESULTS_DIR / "_stats.json"

COOLDOWN_SEC  = 60
MAX_FILE_SIZE = 20 * 1024 * 1024

# ═══════════════════════════════════════════════════════════════════════
# ЛОГГЕР
# ═══════════════════════════════════════════════════════════════════════

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("parser_v12.log", encoding="utf-8"),
    ],
)
log = logging.getLogger("v12free")

# ═══════════════════════════════════════════════════════════════════════
# УТИЛИТЫ
# ═══════════════════════════════════════════════════════════════════════

def send_tg(text: str):
    if not TG_TOKEN or not TG_CHAT_ID:
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
            json={"chat_id": TG_CHAT_ID, "text": f"🤖 [v12]\n{text}"},
            timeout=5,
        )
    except Exception:
        pass

def map_path(unc: str) -> str:
    if unc.startswith(PATH_MAP_FROM):
        return PATH_MAP_TO + unc[len(PATH_MAP_FROM):]
    return unc

def parse_versions_txt(path: Path) -> list[dict]:
    """Парсит latest_versions.txt → список {path, type, rpr, date}"""
    if not path.exists():
        log.error(f"❌ Файл не найден: {path}")
        return []
    items = []
    current_rpr = ""
    line_re = re.compile(
        r'^\s+\[(\S+)\s*\]\s+(.+?)\s+\|\s+(\d{4}-\d{2}-\d{2})\s+\|\s+(.+?)\s*$'
    )
    rpr_re = re.compile(r'^=== (RPR\.\S+) ===')
    for line in path.read_text(encoding="utf-8").splitlines():
        m_rpr = rpr_re.search(line)
        if m_rpr:
            current_rpr = m_rpr.group(1)
            continue
        m = line_re.match(line)
        if m:
            items.append({
                "path":  map_path(m.group(4).strip()),
                "unc":   m.group(4).strip(),
                "type":  m.group(1).strip(),
                "desc":  m.group(2).strip(),
                "date":  m.group(3).strip(),
                "rpr":   current_rpr,
            })
    log.info(f"📋 Считано {len(items)} файлов из {path.name}")
    return items

def classify(doc_type: str) -> str:
    t = doc_type.upper()
    if "ЛИСТ" in t:   return "sheet"
    if "СПЕЦ" in t:   return "spec"
    if "ВЕДОМ" in t:  return "vedomost"
    if "ЭСКИЗ" in t:  return "sketch"
    if "БАЗА" in t:   return "base"
    return "other"

def is_batchable(item: dict) -> bool:
    """Можно ли этот файл включить в батч? 
    MB00*, S00*, V00* в имени файла или листы из одного RPR."""
    basename = os.path.basename(item["path"])
    if BATCH_PATTERNS.search(basename):
        return True
    # Листы одного RPR тоже батчим
    if item["type"].upper() in ("ЛИСТ", "ЛИСТ_УЛ"):
        return True
    return False

# ═══════════════════════════════════════════════════════════════════════
# БАТЧ-ГРУППИРОВКА
# ═══════════════════════════════════════════════════════════════════════

def build_tasks(items: list[dict]) -> list[dict]:
    """
    Группирует файлы в задачи:
      - Батчевые (MB/S/V/ЛИСТ одного RPR) → до 30 файлов в 1 задачу
      - Одиночные (ЭСКИЗ, БАЗА, большие) → по 1 файлу на задачу
    
    Возвращает список task = {"mode": "batch"|"single", "items": [...], "rpr": str}
    """
    # 1. Разделяем на батчевые и одиночные
    batchable = defaultdict(list)   # rpr → [items]
    singles = []

    for item in items:
        if is_batchable(item):
            batchable[item["rpr"]].append(item)
        else:
            singles.append(item)

    # 2. Формируем задачи
    tasks = []

    # Батчевые: группируем por RPR, нарезаем по BATCH_SIZE
    for rpr, rpr_items in batchable.items():
        for i in range(0, len(rpr_items), BATCH_SIZE):
            chunk = rpr_items[i : i + BATCH_SIZE]
            tasks.append({
                "mode":  "batch",
                "items": chunk,
                "rpr":   rpr,
                "count": len(chunk),
            })

    # Одиночные
    for item in singles:
        tasks.append({
            "mode":  "single",
            "items": [item],
            "rpr":   item["rpr"],
            "count": 1,
        })

    # Считаем экономию
    total_files    = len(items)
    total_requests = len(tasks)
    saved          = total_files - total_requests
    batch_tasks    = sum(1 for t in tasks if t["mode"] == "batch")
    single_tasks   = sum(1 for t in tasks if t["mode"] == "single")

    log.info(f"📦 Группировка: {total_files} файлов → {total_requests} запросов")
    log.info(f"   Батчей:    {batch_tasks} (до {BATCH_SIZE} файлов каждый)")
    log.info(f"   Одиночных: {single_tasks}")
    log.info(f"   Экономия:  {saved} запросов ({saved/total_files*100:.0f}%)" if total_files > 0 else "")

    return tasks

# ═══════════════════════════════════════════════════════════════════════
# ПРОМПТ
# ═══════════════════════════════════════════════════════════════════════

PROMPT_SINGLE = """\
Ты — эксперт по граф-БД АЭС (Neo4j). Извлеки ПОЛНЫЙ ГРАФ из документа.
Верни ТОЛЬКО валидный JSON.

{
  "nodes":[{"id":"...","type":"Equipment|Cable|Room|Document|Zone|System|Panel|Sensor",
            "kks":null,"label":"...",
            "properties":{"description":null,"voltage":null,"cable_spec":null,
                          "room":null,"axes":null,"elevation":null,"date":null}}],
  "edges":[{"from":"...","to":"...","type":"LOCATED_IN|CONNECTED_TO|FEEDS|CONTROLS|PART_OF|DOCUMENTED_IN",
            "properties":{"length_m":null,"route":null,"note":null}}],
  "source_doc":{"id":"doc-001","type":"Document","kks":null,"label":"...",
                "properties":{"doc_number":null,"date":null,"doc_type":"other"}},
  "full_text":"полный текст без пропусков",
  "confidence":0.95,
  "graph_stats":{"nodes_count":0,"edges_count":0,"warnings":[]}
}
"""

PROMPT_BATCH = """\
Ты — эксперт по граф-БД АЭС (Neo4j). Тебе даны {count} PDF-документов из одной RPR-папки.
Извлеки ОБЪЕДИНЁННЫЙ ГРАФ из ВСЕХ документов.

Верни ОДИН JSON с объединёнными узлами и рёбрами из всех документов.
Дедупликация: если одно оборудование (KKS) встречается в нескольких листах — один узел.

{{
  "nodes":[{{"id":"...","type":"Equipment|Cable|Room|Document|Zone|System|Panel|Sensor",
            "kks":null,"label":"...",
            "properties":{{"description":null,"voltage":null,"cable_spec":null,
                          "room":null,"axes":null,"elevation":null,"date":null}}}}],
  "edges":[{{"from":"...","to":"...","type":"LOCATED_IN|CONNECTED_TO|FEEDS|CONTROLS|PART_OF|DOCUMENTED_IN",
            "properties":{{"length_m":null,"route":null,"note":null}}}}],
  "source_docs":[{{"filename":"...","doc_type":"..."}}],
  "full_text":"объединённый текст из всех документов",
  "confidence":0.95,
  "files_processed":{count},
  "graph_stats":{{"nodes_count":0,"edges_count":0,"warnings":[]}}
}}
"""

# ═══════════════════════════════════════════════════════════════════════
# CASCADE ROUTER
# ═══════════════════════════════════════════════════════════════════════

class CascadeRouter:
    def __init__(self, keys, models):
        self.keys = keys
        self.models = models
        self._key_idx = 0
        self._model_idx = 0
        self._lock = threading.Lock()
        self._cooldowns = {k["id"]: 0.0 for k in keys}
        self._key_model_dead = set()
        self._consecutive_fails = 0
        log.info(f"🚦 Cascade: {len(keys)} ключей × {len(models)} моделей")

    def get_target(self):
        with self._lock:
            total_combos = len(self.keys) * len(self.models)
            tried = 0
            while tried < total_combos:
                model = self.models[self._model_idx % len(self.models)]
                key   = self.keys[self._key_idx % len(self.keys)]
                combo = (key["id"], model)
                now   = time.time()
                if combo not in self._key_model_dead and now > self._cooldowns[key["id"]]:
                    return key, model
                self._key_idx += 1
                tried += 1
                if self._key_idx % len(self.keys) == 0:
                    all_dead = all(
                        (k["id"], model) in self._key_model_dead or
                        now <= self._cooldowns[k["id"]]
                        for k in self.keys
                    )
                    if all_dead:
                        self._model_idx += 1
                        if self._model_idx < len(self.models):
                            new_model = self.models[self._model_idx]
                            self._key_idx = 0
                            msg = f"📉 Даунгрейд → {new_model}"
                            log.warning(msg); send_tg(msg)
            raise RuntimeError("🛑 Все модели исчерпаны!")

    def report_429(self, key_id, model, is_daily=False):
        with self._lock:
            if is_daily:
                self._key_model_dead.add((key_id, model))
                log.warning(f"💀 {key_id} мёртв для {model}")
            else:
                self._cooldowns[key_id] = time.time() + COOLDOWN_SEC
                log.warning(f"⏸ {key_id} кулдаун {COOLDOWN_SEC}с")
            self._key_idx += 1

    def report_success(self):
        with self._lock:
            self._consecutive_fails = 0

    def status(self):
        with self._lock:
            model = self.models[self._model_idx % len(self.models)] if self._model_idx < len(self.models) else "ИСЧЕРПАНЫ"
            alive = sum(1 for k in self.keys if time.time() > self._cooldowns[k["id"]])
            return f"{model} | {alive}/{len(self.keys)} ключей"

# ═══════════════════════════════════════════════════════════════════════
# РАЗВЕДКА МОДЕЛЕЙ
# ═══════════════════════════════════════════════════════════════════════

def recon_models(keys):
    result = {}
    log.info("🔍 Разведка моделей...")
    for k in keys:
        try:
            client = genai.Client(api_key=k["key"])
            models = [m.name.replace("models/", "") for m in client.models.list()]
            result[k["id"]] = models
            log.info(f"  🔑 {k['id']} ({k['acc']}): {len(models)} моделей ✅")
        except Exception as e:
            log.warning(f"  ⚠️ {k['id']}: {e}")
            result[k["id"]] = []
    return result

def filter_hierarchy(recon):
    all_available = set()
    for models in recon.values():
        all_available.update(models)
    
    filtered = []
    for m_target in MODEL_HIERARCHY:
        # Ищем точное совпадение или по префиксу (напр. gemini-1.5-flash-latest)
        if m_target in all_available:
            filtered.append(m_target)
        else:
            candidates = [a for a in all_available if a.startswith(m_target)]
            if candidates:
                best_match = min(candidates, key=len)
                if best_match not in filtered:
                    filtered.append(best_match)
    
    log.info(f"📊 Доступные: {filtered}")
    return filtered

# ═══════════════════════════════════════════════════════════════════════
# INFERENCE WORKER — поддержка batch и single
# ═══════════════════════════════════════════════════════════════════════

def inference_worker(task_q, result_q, router, stop_event, worker_id, results_dir):
    tag = f"[W{worker_id:02d}]"

    while not stop_event.is_set():
        try:
            task = task_q.get(timeout=2)
        except Empty:
            continue

        mode  = task["mode"]
        items = task["items"]
        rpr   = task["rpr"]

        # ─── Проверка файлов ──────────────────────────────────────────
        valid_items = []
        for item in items:
            fp = item["path"]
            if not os.path.exists(fp):
                result_q.put({"status": "SKIP", "file": fp, "reason": "not_found",
                              "cat": classify(item["type"]), "files_in_req": 0})
                continue
            sz = os.path.getsize(fp)
            if sz == 0:
                result_q.put({"status": "SKIP", "file": fp, "reason": "empty",
                              "cat": classify(item["type"]), "files_in_req": 0})
                continue
            if sz > MAX_FILE_SIZE:
                result_q.put({"status": "SKIP", "file": fp, "reason": "too_large",
                              "cat": classify(item["type"]), "files_in_req": 0})
                continue
            valid_items.append(item)

        if not valid_items:
            continue

        # ─── Попытка с каскадом ───────────────────────────────────────
        for attempt in range(len(API_KEYS) * 2):
            if stop_event.is_set():
                break
            try:
                key_info, model_name = router.get_target()
            except RuntimeError as e:
                for item in valid_items:
                    result_q.put({"status": "FATAL", "file": item["path"],
                                  "reason": str(e), "cat": classify(item["type"]),
                                  "files_in_req": 0})
                stop_event.set()
                break

            try:
                client = genai.Client(api_key=key_info["key"])

                # ─── Собираем contents ────────────────────────────────
                contents = []
                total_bytes = 0
                loaded_files = []

                for item in valid_items:
                    with open(item["path"], "rb") as f:
                        data = f.read()
                    total_bytes += len(data)
                    if total_bytes > BATCH_MAX_BYTES:
                        log.warning(f"⚠️ {tag} Превышен лимит {BATCH_MAX_BYTES//1024//1024}МБ, обрезаю батч")
                        break
                    contents.append(types.Part.from_bytes(
                        data=data, mime_type="application/pdf"
                    ))
                    loaded_files.append(item)

                # Промпт
                if mode == "batch" and len(loaded_files) > 1:
                    prompt = PROMPT_BATCH.format(count=len(loaded_files))
                    label = f"BATCH({len(loaded_files)})"
                else:
                    prompt = PROMPT_SINGLE
                    label = "SINGLE"

                contents.append(prompt)

                log.info(
                    f"🧠 {tag} {label} | {rpr[:30]} | {model_name} | {key_info['id']} | "
                    f"{len(loaded_files)} файлов | {total_bytes//1024}KB"
                )

                # ─── API запрос с таймаутом ───────────────────────────
                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
                    timeout_sec = 120 + len(loaded_files) * 10  # больше файлов = больше времени
                    fut = ex.submit(
                        client.models.generate_content,
                        model=model_name,
                        contents=contents,
                        config=types.GenerateContentConfig(
                            response_mime_type="application/json",
                            temperature=0,
                        ),
                    )
                    try:
                        response = fut.result(timeout=timeout_sec)
                    except concurrent.futures.TimeoutError:
                        raise TimeoutError(f"Таймаут {timeout_sec}с")

                if not response.text:
                    raise ValueError("Пустой ответ")

                # ─── Сохраняем результат ──────────────────────────────
                data = json.loads(response.text) if isinstance(response.text, str) else {}

                rpr_short = rpr.replace("RPR.", "").replace(".", "_")[:40]
                h = hashlib.md5(rpr.encode()).hexdigest()[:6]
                if mode == "batch":
                    result_file = results_dir / f"BATCH_{rpr_short}_{h}.json"
                else:
                    stem = Path(os.path.basename(loaded_files[0]["path"])).stem
                    result_file = results_dir / f"{stem}_{h}.json"

                data["_meta"] = {
                    "mode":      mode,
                    "rpr":       rpr,
                    "files":     [i["path"] for i in loaded_files],
                    "types":     [i["type"] for i in loaded_files],
                    "model":     model_name,
                    "key":       key_info["id"],
                    "count":     len(loaded_files),
                    "size_kb":   total_bytes // 1024,
                    "parsed_at": datetime.now().isoformat(),
                }

                result_file.write_text(
                    json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
                )

                router.report_success()
                for item in loaded_files:
                    result_q.put({
                        "status":       "SUCCESS",
                        "file":         item["path"],
                        "result":       str(result_file),
                        "model":        model_name,
                        "key":          key_info["id"],
                        "cat":          classify(item["type"]),
                        "nodes":        len(data.get("nodes", [])),
                        "edges":        len(data.get("edges", [])),
                        "files_in_req": len(loaded_files),
                    })

                log.info(
                    f"✅ {tag} {label} {rpr_short} | "
                    f"N:{len(data.get('nodes', []))} E:{len(data.get('edges', []))} | "
                    f"{len(loaded_files)} файлов за 1 запрос"
                )
                time.sleep(random.uniform(2.0, 4.0))
                break  # Успех

            except Exception as e:
                es = str(e)
                if "ResourceExhausted" in es or "429" in es:
                    is_daily = "per_day" in es.lower() or "daily" in es.lower()
                    router.report_429(key_info["id"], model_name, is_daily=is_daily)
                    time.sleep(random.uniform(2, 5))
                    continue
                elif "400" in es and ("too large" in es.lower() or "token" in es.lower()):
                    # Батч слишком большой — разбиваем пополам и отправляем назад
                    if mode == "batch" and len(valid_items) > 1:
                        mid = len(valid_items) // 2
                        task_q.put({"mode": "batch", "items": valid_items[:mid],
                                    "rpr": rpr, "count": mid})
                        task_q.put({"mode": "batch", "items": valid_items[mid:],
                                    "rpr": rpr, "count": len(valid_items) - mid})
                        log.warning(f"✂️ {tag} Разбиваю батч {len(valid_items)} → {mid}+{len(valid_items)-mid}")
                        break
                    else:
                        for item in valid_items:
                            result_q.put({"status": "SKIP", "file": item["path"],
                                          "reason": "api_too_large",
                                          "cat": classify(item["type"]),
                                          "files_in_req": 0})
                        break
                elif isinstance(e, TimeoutError):
                    log.warning(f"⏱ {tag} Таймаут, пробуем другой ключ")
                    continue
                else:
                    log.error(f"❌ {tag} {rpr_short}: {es[:150]}")
                    for item in valid_items:
                        result_q.put({"status": "ERROR", "file": item["path"],
                                      "reason": es[:200],
                                      "cat": classify(item["type"]),
                                      "files_in_req": 0})
                    break
        else:
            for item in valid_items:
                result_q.put({"status": "ERROR", "file": item["path"],
                              "reason": "max_retries",
                              "cat": classify(item["type"]),
                              "files_in_req": 0})

    log.debug(f"{tag} завершён")

# ═══════════════════════════════════════════════════════════════════════
# MAIN
# ═══════════════════════════════════════════════════════════════════════

def main():
    ap = argparse.ArgumentParser(description="Parser v12 Free — 6 Keys + Batch")
    ap.add_argument("--limit",      type=int,  default=1000)
    ap.add_argument("--batch-size", type=int,  default=BATCH_SIZE, help="Макс файлов в батче")
    ap.add_argument("--workers",    type=int,  default=10)
    ap.add_argument("--dry-run",    action="store_true")
    ap.add_argument("--recon",      action="store_true")
    ap.add_argument("--type",       type=str,  default=None)
    args = ap.parse_args()

    batch_sz = args.batch_size

    # 1. Разведка
    recon = recon_models(API_KEYS)
    available_models = filter_hierarchy(recon)

    if args.recon:
        print("\n" + "="*60 + "\n  РАЗВЕДКА МОДЕЛЕЙ\n" + "="*60)
        for kid, models in recon.items():
            acc = next(k["acc"] for k in API_KEYS if k["id"] == kid)
            avail = [m for m in MODEL_HIERARCHY if m in models]
            print(f"  {kid:<8} ({acc:<15}) → {len(avail)}: {', '.join(avail)}")
        print(f"\n  Иерархия: {available_models}\n" + "="*60)
        return

    if not available_models:
        log.error("❌ Нет доступных моделей!")
        return

    # 2. Парсим список файлов
    all_items = parse_versions_txt(VERSIONS_TXT)
    if not all_items:
        return

    if args.type:
        all_items = [i for i in all_items if args.type.upper() in i["type"].upper()]

    items = all_items[:args.limit]
    type_counts = Counter(i["type"] for i in items)
    cat_counts  = Counter(classify(i["type"]) for i in items)

    # 3. Группировка
    tasks = build_tasks(items)
    batch_tasks  = [t for t in tasks if t["mode"] == "batch"]
    single_tasks = [t for t in tasks if t["mode"] == "single"]

    log.info(f"📋 {len(items)} файлов → {len(tasks)} запросов | "
             f"📦 {len(batch_tasks)} батчей, 🔹 {len(single_tasks)} одиночных")

    # 4. Dry run
    if args.dry_run:
        print(f"\n{'='*65}")
        print(f"  DRY RUN v12 Free + Batch Grouping")
        print(f"{'='*65}")
        print(f"  Файлов:      {len(items):,} (из {len(all_items):,})")
        print(f"  Запросов:    {len(tasks):,}")
        print(f"  ├─ Батчей:   {len(batch_tasks):,} (до {BATCH_SIZE} файлов)")
        print(f"  └─ Одиночных:{len(single_tasks):,}")
        saved = len(items) - len(tasks)
        print(f"  Экономия:    {saved:,} запросов ({saved/len(items)*100:.0f}%)" if items else "")
        print(f"  Ключей:      {len(API_KEYS)}")
        print(f"  Моделей:     {available_models}")
        print(f"  Воркеров:    {args.workers}")
        print(f"  Вывод:       {RESULTS_DIR}")
        print(f"\n  По типам:")
        for t, c in type_counts.most_common():
            batchable_flag = "📦" if any(is_batchable(i) for i in items if i["type"] == t) else "🔹"
            print(f"    {batchable_flag} {t:<15} {c:>5}")
        print(f"\n  Примеры батчей:")
        for bt in batch_tasks[:5]:
            names = [os.path.basename(i["path"])[:30] for i in bt["items"][:3]]
            print(f"    📦 {bt['rpr'][:35]} → {bt['count']} файлов | {', '.join(names)}...")
        print(f"\n  Первые 5 одиночных:")
        for st in single_tasks[:5]:
            item = st["items"][0]
            exists = "✅" if os.path.exists(item["path"]) else "❌"
            print(f"    {exists} [{item['type']:<12}] {os.path.basename(item['path'])[:50]}")
        print(f"{'='*65}")
        return

    # 5. Запуск
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    router = CascadeRouter(API_KEYS, available_models)

    task_q   = Queue()
    result_q = Queue()
    stop     = threading.Event()

    for t in tasks:
        task_q.put(t)

    threads = []
    for i in range(args.workers):
        t = threading.Thread(
            target=inference_worker,
            args=(task_q, result_q, router, stop, i + 1, RESULTS_DIR),
        )
        t.start()
        threads.append(t)

    start_t = time.time()
    start_msg = (
        f"🚀 v12 Free+Batch | {len(items)} файлов → {len(tasks)} запросов\n"
        f"📦 {len(batch_tasks)} батчей + 🔹 {len(single_tasks)} одиночных\n"
        f"{len(API_KEYS)} ключей | {args.workers} потоков\n"
        f"Модели: {', '.join(available_models[:3])}"
    )
    log.info(start_msg.replace("\n", " | "))
    send_tg(start_msg)

    # 6. Монитор
    ok = 0; errors = 0; skips = 0
    cat_stats = defaultdict(lambda: {"ok": 0, "err": 0, "skip": 0, "nodes": 0, "edges": 0})
    model_usage = Counter()
    requests_made = 0
    last_tg = time.time()

    def _sig(s, f):
        log.warning("⚠️ Shutdown"); stop.set()
    signal.signal(signal.SIGINT, _sig)

    try:
        while not stop.is_set():
            if task_q.empty() and all(not t.is_alive() for t in threads):
                break
            try:
                msg = result_q.get(timeout=5)
            except Empty:
                el = (time.time() - start_t) / 60
                spd = ok / el if el > 0 else 0
                log.info(f"💓 {el:.1f}мин | ✅{ok} ❌{errors} ⏭{skips} | {spd:.1f}ф/мин | 🚦 {router.status()}")
                continue

            cat = msg.get("cat", "other")
            if msg["status"] == "SUCCESS":
                ok += 1
                cat_stats[cat]["ok"] += 1
                cat_stats[cat]["nodes"] += msg.get("nodes", 0)
                cat_stats[cat]["edges"] += msg.get("edges", 0)
                model_usage[msg.get("model", "?")] += 1
            elif msg["status"] == "SKIP":
                skips += 1
                cat_stats[cat]["skip"] += 1
            elif msg["status"] == "FATAL":
                log.error(f"🛑 ФАТАЛ: {msg['reason']}")
                stop.set()
            else:
                errors += 1
                cat_stats[cat]["err"] += 1

            total = ok + errors + skips
            if total % 100 == 0 or (time.time() - last_tg) > 300:
                el  = (time.time() - start_t) / 60
                spd = ok / el if el > 0 else 0
                pct = total / len(items) * 100 if items else 0
                tg_text = (
                    f"📊 {total}/{len(items)} ({pct:.0f}%)\n"
                    f"✅{ok} ❌{errors} ⏭{skips}\n"
                    f"⚡ {spd:.1f}ф/мин\n"
                    f"🚦 {router.status()}"
                )
                log.info(tg_text.replace("\n", " | "))
                if total % 100 == 0:
                    send_tg(tg_text)
                last_tg = time.time()

    except KeyboardInterrupt:
        log.warning("🛑 Прервано")
        stop.set()

    # 7. Финал
    stop.set()
    for t in threads:
        t.join(timeout=30)

    elapsed = time.time() - start_t
    speed = ok / (elapsed / 60) if elapsed > 0 else 0

    stats = {
        "total_files": ok + errors + skips,
        "total_requests": len(tasks),
        "ok": ok, "errors": errors, "skips": skips,
        "elapsed_min": round(elapsed / 60, 1),
        "speed_files_per_min": round(speed, 1),
        "batch_size": BATCH_SIZE,
        "batch_tasks": len(batch_tasks),
        "single_tasks": len(single_tasks),
        "models": dict(model_usage),
        "categories": {k: dict(v) for k, v in cat_stats.items()},
    }
    STATS_FILE.write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")

    final = f"""
{'='*65}
  🏁 ФИНАЛ v12 Free + Batch
{'='*65}
  ✅ Успешно:   {ok}
  ❌ Ошибки:    {errors}
  ⏭ Пропущено: {skips}
  ⏱ Время:     {elapsed/60:.1f} мин
  ⚡ Скорость:  {speed:.1f} файлов/мин
  📦 Запросов:  {len(tasks)} (вместо {len(items)}, экономия {len(items)-len(tasks)})

  📊 По категориям:
"""
    for cat, s in sorted(cat_stats.items()):
        avg_n = s["nodes"] / s["ok"] if s["ok"] > 0 else 0
        avg_e = s["edges"] / s["ok"] if s["ok"] > 0 else 0
        final += f"    {cat:<12} ✅{s['ok']:>4} ❌{s['err']:>3} ⏭{s['skip']:>3} | avg N:{avg_n:.0f} E:{avg_e:.0f}\n"

    final += f"\n  🤖 Модели: {dict(model_usage)}\n{'='*65}"
    log.info(final)
    send_tg(f"🏁 v12\n✅{ok} ❌{errors} ⏭{skips}\n{elapsed/60:.1f}мин | {speed:.1f}ф/мин\nЗапросов: {len(tasks)} (экономия {len(items)-len(tasks)})")


if __name__ == "__main__":
    main()
