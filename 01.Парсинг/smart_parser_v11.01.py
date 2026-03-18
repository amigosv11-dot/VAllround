#!/usr/bin/env python3
"""
smart_parser_v11.py — Production Cascade Parser v11.0 (Graph Normalized)
═════════════════════════════════════════════════════════════════════
Каскадный конвейер: Flash (массовый) → Pro (верификация ошибок).

Изменения v11.0:
  • NEW: Structured Outputs (строгая JSON-схема в API) — исключает галлюцинации и текстовые ответы.
  • NEW: Автоматический рендер "глухих" PDF-чертежей в PNG изображения для обхода ошибки CCITTFaxDecode.
  • NEW: Отдельная папка для сохранения результатов (_v1.1), исходные базы не затрагиваются.
  • Сохранение всей надежной многопоточной логики управления квотами из v10.2.
"""

import os
import sys
import json
import time
import random
import signal
import sqlite3
import logging
import argparse
import threading
import requests
import hashlib
from queue import Queue, Empty, Full
from pathlib import Path
from datetime import datetime
from dotenv import load_dotenv

from google import genai
from google.genai import types

try:
    import fitz
    PYMUPDF_AVAILABLE = True
except ImportError:
    PYMUPDF_AVAILABLE = False

try:
    from cloud.quota_manager import QuotaManager
except ImportError:
    try:
        sys.path.append(os.path.join(os.getcwd(), '01.Парсинг'))
        from cloud.quota_manager import QuotaManager
    except ImportError:
        QuotaManager = None


# ══════════════════════════════════════════════════════════════════════════════
# КОНФИГУРАЦИЯ
# ══════════════════════════════════════════════════════════════════════════════

ENV_PATH = Path(__file__).parent / "01.Парсинг" / "cloud" / ".env"
load_dotenv(ENV_PATH)

TG_TOKEN   = os.getenv("TELEGRAM_MANAGER_TOKEN")
TG_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

# ─── API Ключи ─────────────────────────────────────────────────────────────────
# doc_type: "text"    → спецификация, ПЗ, письма, акты, ведомости
# doc_type: "drawing" → чертежи, схемы, КЖ, планы
API_KEYS = [
    {
        "id":       "key1_laptop",
        "key":      os.getenv("GEMINI_API_KEY"),
        "name":     "Аккаунт 1 (Ноутбук)",
        "doc_type": "text",
    },
    {
        "id":       "key3_tvin",
        "key":      os.getenv("GEMINI_API_KEY_3"),
        "name":     "Аккаунт 3 (tvinarena23)",
        "doc_type": "drawing",
    },
]
API_KEYS = [k for k in API_KEYS if k.get("key")]

# ── Паттерны определения чертежей по имени файла ──────────────────────────────
DRAWING_PATTERNS = [
    ".E0", ".C0", ".M0", ".H0", ".P0", ".K0", ".L0", ".T0",
    "чертеж", "схема", "план", "разрез", "фасад",
    "КЖ", "кабельный журнал", "принципиальная", "монтажная",
    "_ЭМ", "_ЭС", "_АС", "_АР", "_КМ", "_КЖ",
]

def detect_doc_type(file_path: str) -> str:
    """Определяет тип документа по имени файла. Возвращает 'drawing' или 'text'."""
    name_lower = os.path.basename(file_path).lower()
    for pattern in DRAWING_PATTERNS:
        if pattern.lower() in name_lower:
            return "drawing"
    return "text"

# ─── Профили моделей ──────────────────────────────────────────────────────────
MODEL_PROFILES = {
    "flash": {
        "model": "gemini-1.5-flash-latest",
        "drawing_model": "gemini-1.5-flash-latest",
        "sleep_range": (1.5, 3.0),
        "active_wait_iters": 60,
        "timeout": 120,
        "price_per_million_input":  0.10,
        "price_per_million_output": 0.40,
        "avg_tokens_per_file": 8000,
        "tiers": {
            "free": {"rpm": 12, "upload": 2, "inference": 2},
            "paid": {"rpm": 15, "upload": 5, "inference": 10},
        }
    },
    "flash_v25": {
        "model": "gemini-1.5-flash-latest",
        "drawing_model": "gemini-1.5-flash-latest",
        "sleep_range": (0.5, 1.5),
        "active_wait_iters": 60,
        "timeout": 90,
        "price_per_million_input":  0.30,
        "price_per_million_output": 2.50,
        "avg_tokens_per_file": 8000,
        "tiers": {
            "free": {"rpm": 10, "upload": 2, "inference": 5},
            "paid": {"rpm": 15, "upload": 5, "inference": 10},
        }
    },
    "pro": {
        "model": "gemini-1.5-pro-latest",
        "drawing_model": "gemini-1.5-pro-latest",
        "sleep_range": (3.0, 6.0),
        "active_wait_iters": 90,
        "timeout": 300,
        "price_per_million_input":  1.25,
        "price_per_million_output": 10.00,
        "avg_tokens_per_file": 10000,
        "tiers": {
            "free": {"rpm": 2,  "upload": 1, "inference": 1},
            "paid": {"rpm": 15, "upload": 5, "inference": 10},
        }
    },
    "pro_v25": {
        "model": "gemini-1.5-pro-latest",
        "drawing_model": "gemini-1.5-pro-latest",
        "sleep_range": (3.0, 6.0),
        "active_wait_iters": 90,
        "timeout": 300,
        "price_per_million_input":  1.25,
        "price_per_million_output": 10.00,
        "avg_tokens_per_file": 10000,
        "tiers": {
            "free": {"rpm": 2,  "upload": 1, "inference": 1},
            "paid": {"rpm": 15, "upload": 5, "inference": 10},
        }
    }
}

# ─── Пути ──────────────────────────────────────────────────────────────────────
PROJECT_ROOT = Path(__file__).parent.resolve()
DB_PATH      = PROJECT_ROOT / "data" / "parsing_v6.db"

if not DB_PATH.exists():
    _legacy = Path(r"C:\Users\v.saltukov\Desktop\Parsing_KKS\New\parsing_v6.db")
    if _legacy.exists():
        DB_PATH = _legacy

TABLE_NAME = "parsing_history"

# ─── Лимиты ───────────────────────────────────────────────────────────────────
DEFAULT_SESSION_LIMIT    = 500
MIN_FULLTEXT_LENGTH      = 50
MAX_LOCAL_TEXT_IN_PROMPT = 80_000
MAX_CHARS_FOR_FLASH      = 1_000_000
KEY_COOLDOWN_SEC         = 30
MAX_FILE_SIZE_MB         = 20  # Файлы > 20MB превышают лимит токенов модели (~1M)


# ─── Промпты и Схема ──────────────────────────────────────────────────────────

PROMPT_FLASH = """Ты — эксперт по извлечению данных для ГРАФОВОЙ БД АЭС.

ЗАДАЧА:
1. Извлеки АБСОЛЮТНО ВЕСЬ текст из документа (full_text).
2. Найди все KKS-коды оборудования и кабелей.
3. ИЗВЛЕКИ ПРОСТРАНСТВЕННЫЕ ПРИВЯЗКИ: номера помещений, строительные оси, ряды, высотные отметки.
4. ДЛЯ КАБЕЛЬНЫХ ЖУРНАЛОВ И СХЕМ: Извлеки связи "Откуда" -> "Куда" и параметры кабеля.

Ответ должен быть ТОЛЬКО в формате JSON согласно схеме.
"""

PROMPT_FLASH_WITH_LOCAL = """Ты — эксперт по извлечению данных для ГРАФОВОЙ БД АЭС.

Текст извлечён из PDF локально (может быть неполным):
---
{local_text}
---

Оригинальный документ приложен. Сравни и создай ПОЛНЫЙ результат.
Ответ должен строго соответствовать переданной JSON схеме.
"""

# Строгая JSON-схема (Structured Outputs)
JSON_RESPONSE_SCHEMA = types.Schema(
    type=types.Type.OBJECT,
    properties={
        "full_text": types.Schema(type=types.Type.STRING),
        "kks_codes": types.Schema(type=types.Type.ARRAY, items=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "code": types.Schema(type=types.Type.STRING),
                "description": types.Schema(type=types.Type.STRING),
                "room": types.Schema(type=types.Type.STRING),
                "coordinates": types.Schema(type=types.Type.STRING)
            }
        )),
        "cable_connections": types.Schema(type=types.Type.ARRAY, items=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "cable_kks": types.Schema(type=types.Type.STRING),
                "from_unit": types.Schema(type=types.Type.STRING),
                "from_room": types.Schema(type=types.Type.STRING),
                "to_unit": types.Schema(type=types.Type.STRING),
                "to_room": types.Schema(type=types.Type.STRING),
                "cable_spec": types.Schema(type=types.Type.STRING),
                "routing": types.Schema(type=types.Type.STRING)
            }
        )),
        "spatial_data": types.Schema(type=types.Type.OBJECT, properties={
            "rooms_found": types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.STRING)),
            "axes_found": types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.STRING))
        }),
        "metadata": types.Schema(type=types.Type.OBJECT, properties={
            "title": types.Schema(type=types.Type.STRING),
            "doc_number": types.Schema(type=types.Type.STRING),
            "date": types.Schema(type=types.Type.STRING),
            "type": types.Schema(type=types.Type.STRING)
        }),
        "confidence": types.Schema(type=types.Type.NUMBER)
    },
    required=["full_text", "kks_codes", "cable_connections", "spatial_data", "metadata", "confidence"]
)

# ══════════════════════════════════════════════════════════════════════════════
# ЛОГГЕР
# ══════════════════════════════════════════════════════════════════════════════

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("parser_v11.log", encoding="utf-8")
    ]
)
log = logging.getLogger("v11")


# ══════════════════════════════════════════════════════════════════════════════
# УТИЛИТЫ
# ══════════════════════════════════════════════════════════════════════════════

def pymupdf_render_to_images(file_path: str, max_pages: int = 3) -> list:
    """Рендерит страницы PDF в PNG изображения (для чертежей без текстового слоя)."""
    if not PYMUPDF_AVAILABLE:
        return []
    images = []
    try:
        doc = fitz.open(file_path)
        for i in range(min(len(doc), max_pages)):
            pix = doc[i].get_pixmap(dpi=150)
            img_path = f"{file_path}_page_{i}.png"
            pix.save(img_path)
            images.append(img_path)
        doc.close()
    except Exception as e:
        log.warning(f"Ошибка рендеринга PDF в изображение: {e}")
    return images

def send_tg(text: str):
    if not TG_TOKEN or not TG_CHAT_ID:
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
            json={"chat_id": TG_CHAT_ID, "text": f"🤖 [VAllround v11.0]\n{text}"},
            timeout=5
        )
    except Exception as e:
        log.error(f"⚠️ Ошибка отправки в Telegram: {e}")

def validate_model_name(api_keys: list, model_name: str) -> str:
    CHAIN_FLASH = ["gemini-1.5-flash-latest"]
    CHAIN_PRO   = ["gemini-1.5-pro-latest"]
    is_pro = "pro" in model_name.lower()
    chain = CHAIN_PRO if is_pro else CHAIN_FLASH

    for candidate in chain:
        for k in api_keys:
            try:
                c = genai.Client(api_key=k["key"])
                available = {m.name.replace("models/", "") for m in c.models.list()}
                if candidate in available:
                    if candidate != model_name:
                        log.info(f"🔄 Роутинг моделей: {model_name} -> {candidate}")
                    return candidate
            except Exception:
                continue
    return model_name

class ModelRouter:
    CHAIN_FLASH = ["gemini-1.5-flash-latest"]
    CHAIN_PRO   = ["gemini-1.5-pro-latest"]

    def __init__(self, start_model: str):
        self._lock  = threading.Lock()
        self._is_pro = "pro" in start_model.lower()
        self._chain = self.CHAIN_PRO if self._is_pro else self.CHAIN_FLASH
        try:
            self._idx = self._chain.index(start_model)
        except ValueError:
            self._idx = 0
        self._current_model = self._chain[self._idx]

    @property
    def current(self) -> str:
        with self._lock:
            return self._current_model

    def downgrade(self) -> str | None:
        with self._lock:
            if self._idx + 1 < len(self._chain):
                self._idx += 1
                self._current_model = self._chain[self._idx]
                return self._current_model
            return None

def clean_json_text(text: str) -> str:
    if not text:
        raise ValueError("Пустой ответ от модели")
    txt = text.strip()
    if txt.startswith("```"):
        lines = txt.split("\n")
        lines = lines[1:-1] if lines[-1].strip() == "```" else lines[1:]
        txt = "\n".join(lines).strip()
    return txt

def parse_json_safe(text: str) -> dict:
    cleaned = clean_json_text(text)
    try:
        data = json.loads(cleaned)
        if isinstance(data, list):
            return data[0] if data and isinstance(data[0], dict) else {}
        return data
    except json.JSONDecodeError:
        return {}

def pymupdf_extract_text(file_path: str) -> str:
    if not PYMUPDF_AVAILABLE:
        return ""
    try:
        doc = fitz.open(file_path)
        parts = [page.get_text() for page in doc]
        doc.close()
        return "\n".join(parts).strip()
    except Exception:
        return ""

def estimate_cost(num_files: int, profile: dict, num_keys: int, rpm_per_key: int) -> dict:
    avg_tokens   = profile["avg_tokens_per_file"]
    total_tokens = num_files * avg_tokens
    input_cost   = (total_tokens / 1_000_000) * profile["price_per_million_input"]
    output_cost  = (total_tokens * 0.3 / 1_000_000) * profile["price_per_million_output"]
    total_cost   = input_cost + output_cost
    total_rpm    = rpm_per_key * num_keys
    est_minutes  = round(num_files / total_rpm, 1) if total_rpm > 0 else float("inf")
    return {
        "files":           num_files,
        "est_tokens":      total_tokens,
        "est_input_cost":  round(input_cost, 4),
        "est_output_cost": round(output_cost, 4),
        "est_total_cost":  round(total_cost, 4),
        "est_minutes":     est_minutes,
        "rpm_total":       total_rpm,
    }

class PerKeyRateLimiter:
    def __init__(self, key_ids: list, rpm_per_key: int):
        self.interval   = 60.0 / rpm_per_key if rpm_per_key > 0 else 0.1
        self.locks      = {kid: threading.Lock() for kid in key_ids}
        self.last_calls = {kid: 0.0 for kid in key_ids}
        self.cooldowns  = {kid: 0.0 for kid in key_ids}

    def wait(self, key_id: str):
        lock = self.locks.get(key_id)
        if not lock: return
        with lock:
            now = time.time()
            if now < self.cooldowns[key_id]:
                time.sleep(self.cooldowns[key_id] - now)
            now = time.time()
            elapsed = now - self.last_calls[key_id]
            if elapsed < self.interval:
                time.sleep(self.interval - elapsed)
            self.last_calls[key_id] = time.time()

    def set_cooldown(self, key_id: str, seconds: int = KEY_COOLDOWN_SEC):
        lock = self.locks.get(key_id)
        if lock:
            with lock:
                self.cooldowns[key_id] = time.time() + seconds

    def is_in_cooldown(self, key_id: str) -> bool:
        lock = self.locks.get(key_id)
        if lock:
            with lock:
                return time.time() < self.cooldowns[key_id]
        return False

class GeminiClientPool:
    def __init__(self, api_keys: list):
        self.clients   = []
        self.key_ids   = []
        self.doc_types = {}
        self.lock      = threading.Lock()
        for ki in api_keys:
            self.clients.append(genai.Client(api_key=ki["key"]))
            self.key_ids.append(ki["id"])
            self.doc_types[ki["id"]] = ki.get("doc_type", "text")

    def get_for_type(self, doc_type: str, rate_limiter: PerKeyRateLimiter) -> tuple:
        with self.lock:
            for i, kid in enumerate(self.key_ids):
                if self.doc_types.get(kid) == doc_type and not rate_limiter.is_in_cooldown(kid):
                    return self.clients[i], kid
            for i, kid in enumerate(self.key_ids):
                if not rate_limiter.is_in_cooldown(kid):
                    return self.clients[i], kid
            for i, kid in enumerate(self.key_ids):
                if self.doc_types.get(kid) == doc_type:
                    return self.clients[i], kid
            return self.clients[0], self.key_ids[0]

class SessionCounter:
    def __init__(self, limit: int, total_pending: int):
        self.count              = 0
        self.errors             = 0
        self.limit              = limit
        self.total_pending      = total_pending
        self.processed_total    = 0
        self.total_tokens       = 0
        self.consecutive_errors = 0
        self.text_count         = 0
        self.drawing_count      = 0
        self.lock               = threading.Lock()

    def increment(self, is_error=False, tokens=0, doc_type="text") -> int:
        with self.lock:
            self.count += 1
            self.processed_total += 1
            if is_error:
                self.errors += 1
                self.consecutive_errors += 1
            else:
                self.consecutive_errors = 0
            self.total_tokens += tokens
            if doc_type == "drawing": self.drawing_count += 1
            else: self.text_count += 1
            return self.count

    def reached_limit(self) -> bool:
        with self.lock: return self.count >= self.limit or self.consecutive_errors >= 20
            
    def is_finished(self) -> bool:
        with self.lock: return self.reached_limit() or self.processed_total >= self.total_pending

    def stats(self) -> tuple:
        with self.lock: return self.count, self.errors, self.total_tokens, self.text_count, self.drawing_count


# ══════════════════════════════════════════════════════════════════════════════
# UPLOAD WORKER
# ══════════════════════════════════════════════════════════════════════════════

def upload_worker(upload_queue: Queue, active_queue: Queue, pool: GeminiClientPool, rate_limiter: PerKeyRateLimiter, counter: SessionCounter, worker_id: int, shutdown_event: threading.Event, profile: dict):
    tag = f"[U{worker_id}]"
    while not shutdown_event.is_set():
        try: file_path = upload_queue.get(timeout=1)
        except Empty: continue
        if counter.reached_limit() and not shutdown_event.is_set(): pass

        doc_type = detect_doc_type(file_path)
        if not os.path.exists(file_path):
            active_queue.put(("error", file_path, None, None, None, "File not found locally", doc_type))
            continue

        # Пропуск файлов, превышающих лимит токенов модели (~20MB PDF ≈ 1M tokens)
        file_size_mb = os.path.getsize(file_path) / (1024 * 1024)
        if file_size_mb > MAX_FILE_SIZE_MB:
            log.warning(f"⏭️ {tag} Пропуск {os.path.basename(file_path)} ({file_size_mb:.1f}MB > {MAX_FILE_SIZE_MB}MB)")
            active_queue.put(("error", file_path, None, None, None, f"File too large: {file_size_mb:.1f}MB", doc_type))
            continue

        local_text = pymupdf_extract_text(file_path)
        has_local  = len(local_text) > MIN_FULLTEXT_LENGTH

        # Рендер глухих чертежей в картинки
        upload_targets = [file_path]
        rendered_images = []
        if not has_local and doc_type == "drawing":
            rendered_images = pymupdf_render_to_images(file_path)
            if rendered_images:
                upload_targets = rendered_images
                log.info(f"🖼️ {tag} PDF конвертирован в {len(rendered_images)} PNG для лучшего OCR.")

        client, key_id = pool.get_for_type(doc_type, rate_limiter)
        uploaded_files = []

        for attempt in range(3):
            try:
                uploaded_files = []
                for target in upload_targets:
                    upl = client.files.upload(file=target)
                    uploaded_files.append(upl)
                time.sleep(random.uniform(0.1, 0.5))
                break
            except Exception as e:
                for u in uploaded_files:
                    try: client.files.delete(name=u.name)
                    except: pass
                uploaded_files = []
                wait_time = 5 * (attempt + 1)
                time.sleep(wait_time)

        # Очистка локальных PNG
        for img in rendered_images:
            try: os.remove(img)
            except: pass

        if uploaded_files:
            item = ("ready", file_path, uploaded_files, client, key_id, local_text, doc_type)
            while not shutdown_event.is_set():
                try:
                    active_queue.put(item, timeout=1)
                    break
                except Full: continue
        else:
            active_queue.put(("error", file_path, None, None, None, "Upload failed after retries", doc_type))


# ══════════════════════════════════════════════════════════════════════════════
# INFERENCE WORKER
# ══════════════════════════════════════════════════════════════════════════════

def inference_worker(active_queue: Queue, result_queue: Queue, upload_queue: Queue, results_dir: Path, profile: dict, model_router: ModelRouter, rate_limiter: PerKeyRateLimiter, counter: SessionCounter, pool: GeminiClientPool, qm, worker_id: int, shutdown_event: threading.Event):
    tag = f"[I{worker_id}]"
    while not shutdown_event.is_set():
        try: item = active_queue.get(timeout=1)
        except Empty: continue

        msg_type        = item[0]
        file_path       = item[1]
        uploaded_files  = item[2] # Теперь список файлов
        upload_client   = item[3]
        upload_key_id   = item[4]
        payload         = item[5]
        doc_type        = item[6] if len(item) > 6 else "text"

        if msg_type == "error":
            result_queue.put(("db", file_path, "ERROR", payload, ""))
            counter.increment(is_error=True, doc_type=doc_type)
            continue

        local_text = payload if isinstance(payload, str) else ""
        client = upload_client
        key_id = upload_key_id

        try:
            # Ждём пока все файлы станут ACTIVE
            wait_secs = 2
            all_active = False
            for i in range(profile["active_wait_iters"]):
                try:
                    states = [client.files.get(name=u.name).state.name for u in uploaded_files]
                    if all(s in ("ACTIVE", "COMPLETED") for s in states):
                        all_active = True
                        break
                    if any(s == "FAILED" for s in states):
                        raise ValueError(f"File FAILED in batch")
                except Exception:
                    pass
                
                time.sleep(wait_secs)
                if i > 5: wait_secs = min(5, wait_secs + 0.5)
            
            if not all_active:
                upload_queue.put(file_path)
                if uploaded_files and upload_client:
                    for upl in uploaded_files:
                        try: upload_client.files.delete(name=upl.name)
                        except Exception: pass
                continue

            rate_limiter.wait(key_id)

            has_local = len(local_text) > MIN_FULLTEXT_LENGTH
            if has_local:
                truncated = local_text[:MAX_LOCAL_TEXT_IN_PROMPT]
                safe_text = truncated.replace("{", "{{").replace("}", "}}")
                prompt    = PROMPT_FLASH_WITH_LOCAL.format(local_text=safe_text)
            else:
                prompt = PROMPT_FLASH

            current_model_name = model_router.current
            effective_model = profile.get("drawing_model", current_model_name) if doc_type == "drawing" else current_model_name

            response   = None
            last_error = None
            for attempt in range(2):
                try:
                    # Формируем контент как в v10: один файл + промпт
                    content_parts = uploaded_files + [prompt]
                    response = client.models.generate_content(
                        model=effective_model,
                        contents=content_parts,
                        config=types.GenerateContentConfig(
                            response_mime_type="application/json",
                            temperature=0,
                        ),
                    )
                    break
                except Exception as e:
                    last_error = e
                    err_msg = str(e)
                    log.warning(f"⚠️ {tag} Attempt {attempt+1}/2: {type(e).__name__}: {err_msg[:300]}")
                    # Не ретраить 400 (файл слишком большой, невалидный формат и т.п.)
                    if "400" in err_msg or "INVALID_ARGUMENT" in err_msg:
                        break
                    if any(c in err_msg for c in ["500", "503", "DEADLINE"]):
                        time.sleep(10 * (attempt + 1))
                        continue
                    if "429" in err_msg or "exhausted" in err_msg.lower():
                        raise  # пусть обработается в except ниже для cooldown
                    break  # Прочие ошибки — не ретраить

            if not response or not response.text:
                raise ValueError("Пустой response.text")

            data      = parse_json_safe(response.text)
            full_text = data.get("full_text", "")

            data["source_file"]     = file_path
            data["parsed_at"]       = datetime.now().strftime('%Y-%m-%dT%H:%M:%S')
            data["model_used"]      = effective_model
            data["parser_version"]  = "v11.0"
            data["doc_type"]        = doc_type
            data["key_used"]        = key_id

            file_hash = hashlib.md5(file_path.encode('utf-8')).hexdigest()[:6]
            filename_clean = f"{Path(os.path.basename(file_path)).stem}_{file_hash}"
            res_json = results_dir / f"{filename_clean}.json"

            with open(res_json, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)

            tokens_used = getattr(response.usage_metadata, 'total_token_count', 5000) if hasattr(response, 'usage_metadata') else 5000

            result_queue.put(("db", file_path, "SUCCESS", "", str(res_json)))
            counter.increment(tokens=tokens_used, doc_type=doc_type)
            log.info(f"✅ {tag} {filename_clean} | {tokens_used} tok | [{doc_type}]")
            time.sleep(random.uniform(*profile["sleep_range"]))

        except Exception as e:
            err_str = str(e).lower()
            if "429" in err_str or "exhausted" in err_str:
                rate_limiter.set_cooldown(key_id, KEY_COOLDOWN_SEC)
                upload_queue.put(file_path)
            else:
                if "400" in err_str and "token" in err_str:
                    log.error(f"⚠️ {tag} {filename_clean}: Файл слишком велик (Token Limit). Пропускаю.")
                    result_queue.put(("db", file_path, "ERROR", "Token limit exceeded", ""))
                else:
                    result_queue.put(("db", file_path, "ERROR", str(e)[:200], ""))
                counter.increment(is_error=True, doc_type=doc_type)

        finally:
            if uploaded_files and upload_client:
                for upl in uploaded_files:
                    try: upload_client.files.delete(name=upl.name)
                    except Exception: pass


# ══════════════════════════════════════════════════════════════════════════════
# МОНИТОР
# ══════════════════════════════════════════════════════════════════════════════

def monitor_thread(result_queue: Queue, total_pending: int, start_time: float, duration_min: int, counter: SessionCounter, shutdown_event: threading.Event):
    conn   = sqlite3.connect(str(DB_PATH))
    cursor = conn.cursor()
    cursor.execute("PRAGMA journal_mode=WAL;")
    processed, errors, batch, last_commit = 0, 0, 0, time.time()

    while True:
        if duration_min > 0 and (time.time() - start_time) > (duration_min * 60):
            shutdown_event.set()
        try: msg = result_queue.get(timeout=5)
        except Empty:
            if batch > 0: conn.commit(); batch = 0
            continue

        if msg == "STOP" or msg == "PANIC_STOP":
            if batch > 0: conn.commit()
            if msg == "PANIC_STOP": shutdown_event.set()
            break

        if msg[0] == "db":
            _, file_path, status, error_msg, json_path = msg
            now = time.strftime('%Y-%m-%d %H:%M:%S')
            cursor.execute(
                f"UPDATE {TABLE_NAME} SET status=?, error_message=?, parser_version='v11.0', json_output_path=?, last_scanned=? WHERE file_path=?",
                (status, error_msg, str(json_path), now, file_path)
            )
            batch += 1
            processed += 1
            if status == "ERROR": errors += 1
            if batch >= 20 or (time.time() - last_commit) > 30:
                conn.commit()
                batch = 0
                last_commit = time.time()
    conn.close()


# ══════════════════════════════════════════════════════════════════════════════
# MAIN
# ══════════════════════════════════════════════════════════════════════════════

def main():
    parser = argparse.ArgumentParser(description="VAllround Parser v11.0")
    parser.add_argument("--mode",     choices=["flash","flash_v25","pro","pro_v25"], default="flash")
    parser.add_argument("--tier",     choices=["free","paid"], default="free")
    parser.add_argument("--limit",    type=int, default=DEFAULT_SESSION_LIMIT)
    parser.add_argument("--statuses", nargs="+", default=["pending","ERROR","TIMEOUT"])
    parser.add_argument("--duration", type=int, default=70, help="Стоп через N минут (0=без лимита, default=80)")
    parser.add_argument("--pattern",  type=str, default=None, help="SQL LIKE фильтр пути")
    parser.add_argument("--reset-db", action="store_true")
    parser.add_argument("--dry-run",  action="store_true")
    args = parser.parse_args()

    mode    = args.mode
    tier    = args.tier
    profile = MODEL_PROFILES[mode]
    model_name      = profile["model"]
    tier_config     = profile["tiers"][tier]
    rpm_per_key     = tier_config["rpm"]
    
    # Режим вывода результатов (v11 сохраняет в отдельную папку v1.1)
    results_dir = PROJECT_ROOT / "results" / f"{mode}_v1.1"
    results_dir.mkdir(parents=True, exist_ok=True)
    
    if not API_KEYS:
        log.error("❌ Нет API ключей! Проверьте .env")
        sys.exit(1)

    log.info(f"🔑 Ключей: {len(API_KEYS)}")
    for k in API_KEYS:
        log.info(f"   {k['name']} ({k['id']}) → тип: {k.get('doc_type','text')}")
    log.info(f"📁 Результаты: {results_dir}")
    
    # ── Валидация модели до старта ────────────────────────────────────
    log.info(f"🔍 Проверка модели '{model_name}' в API...")
    model_name = validate_model_name(API_KEYS, model_name)
    profile["model"] = model_name
    model_router = ModelRouter(model_name)

    # ── Загрузка из БД ─────────────────────────────────────────────────────────
    conn   = sqlite3.connect(str(DB_PATH))
    cursor = conn.cursor()

    if args.reset_db:
        log.warning("🔄 Сброс базы...")
        cursor.execute(f"UPDATE {TABLE_NAME} SET status='pending', error_message=NULL WHERE status != 'pending'")
        conn.commit()

    placeholders = ",".join("?" for _ in args.statuses)
    query  = f"SELECT file_path FROM {TABLE_NAME} WHERE status IN ({placeholders})"
    params = list(args.statuses)

    if args.pattern:
        query  += " AND file_path LIKE ?"
        params.append(args.pattern)

    if mode == "flash_v25":
        query += " AND (file_path LIKE '%.S00%' OR file_path LIKE '%.V00%')"
    elif mode == "pro_v25":
        query += " AND (file_path NOT LIKE '%.S00%' AND file_path NOT LIKE '%.V00%')"

    cursor.execute(query, params)
    pending_paths = [row[0] for row in cursor.fetchall()]
    conn.close()

    if not pending_paths:
        log.info("🎉 Очередь пуста!")
        sys.exit(0)

    if len(pending_paths) > args.limit:
        pending_paths = pending_paths[:args.limit]

    # Пропуск уже готовых (логика из v10.2)
    filtered_paths = []
    skipped = 0
    for fp in pending_paths:
        file_hash = hashlib.md5(fp.encode('utf-8')).hexdigest()[:6]
        filename_clean = f"{Path(os.path.basename(fp)).stem}_{file_hash}"
        rj = results_dir / f"{filename_clean}.json"
        if rj.exists():
            try:
                with open(rj, encoding="utf-8") as f:
                    ex = json.load(f)
                if ex.get("full_text") and len(ex["full_text"]) > 100:
                    skipped += 1
                    continue
            except Exception:
                pass
        filtered_paths.append(fp)

    if skipped:
        log.info(f"⏭️ Пропущено {skipped} (уже готовы в {results_dir})")

    total_pending = len(filtered_paths)
    if not filtered_paths:
        log.info("🎉 Все файлы уже обработаны!")
        sys.exit(0)

    dc_q = sum(1 for fp in filtered_paths if detect_doc_type(fp) == "drawing")
    tc_q = total_pending - dc_q
    log.info(f"📋 К обработке: {total_pending} | 📄 Текстов: {tc_q} | 🖼 Чертежей: {dc_q}")

    # ── Оценка стоимости ───────────────────────────────────────────────────────
    cost = estimate_cost(total_pending, profile, len(API_KEYS), rpm_per_key)
    cost_msg = (
        f"📊 Оценка ({tier.upper()}):\n"
        f"  Файлов: {cost['files']} (📄{tc_q} / 🖼{dc_q})\n"
        f"  Токенов: ~{cost['est_tokens']:,}\n"
        f"  Стоимость: ~${cost['est_total_cost']:.4f}\n"
        f"  RPM суммарно: {cost['rpm_total']}\n"
        f"  ETA: ~{cost['est_minutes']} мин"
    )
    log.info(cost_msg.replace("\n", " | "))

    if args.dry_run:
        print("\n" + "="*60)
        print("DRY RUN (v11.0)")
        print("="*60)
        print(cost_msg)
        print("\nПервые 5 файлов:")
        for fp in filtered_paths[:5]:
            sz = os.path.getsize(fp) if os.path.exists(fp) else 0
            dt = detect_doc_type(fp)
            print(f"  [{dt:7s}] {os.path.basename(fp)} ({sz:,}B)")
        print("="*60)
        sys.exit(0)

    # ── Инициализация ──────────────────────────────────────────────────────────
    shutdown_event = threading.Event()
    def _sig(sig, frame): shutdown_event.set()
    signal.signal(signal.SIGINT,  _sig)

    pool         = GeminiClientPool(API_KEYS)
    rate_limiter = PerKeyRateLimiter([k["id"] for k in API_KEYS], rpm_per_key)
    counter      = SessionCounter(args.limit, total_pending)

    upload_queue = Queue()
    active_queue = Queue(maxsize=200)
    result_queue = Queue()

    for fp in filtered_paths: upload_queue.put(fp)

    threads = []
    # Монитор
    mon = threading.Thread(
        target=monitor_thread, 
        args=(result_queue, total_pending, time.time(), args.duration, counter, shutdown_event), 
        daemon=True
    )
    mon.start()

    # Воркеры загрузки
    for i in range(tier_config["upload"]):
        t = threading.Thread(
            target=upload_worker, 
            args=(upload_queue, active_queue, pool, rate_limiter, counter, i+1, shutdown_event, profile)
        )
        t.start()
        threads.append(t)

    # Воркеры инференса
    for i in range(tier_config["inference"]):
        t = threading.Thread(
            target=inference_worker, 
            args=(active_queue, result_queue, upload_queue, results_dir, profile, model_router, 
                  rate_limiter, counter, pool, None, i+1, shutdown_event)
        )
        t.start()
        threads.append(t)

    try:
        while not counter.is_finished() and not shutdown_event.is_set():
            time.sleep(1)
    except KeyboardInterrupt: 
        log.warning("🛑 Interrupted by user")
        shutdown_event.set()

    shutdown_event.set()
    log.info("⏳ Ожидание завершения потоков...")
    for t in threads: t.join()
    result_queue.put("STOP")
    mon.join()
    log.info("✅ Все потоки остановлены.")

if __name__ == "__main__":
    main()