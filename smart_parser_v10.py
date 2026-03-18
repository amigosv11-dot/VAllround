#!/usr/bin/env python3
"""
smart_parser_v10.py — Production Cascade Parser v10.2
═════════════════════════════════════════════════════════════════════
Каскадный конвейер: Flash (массовый) → Pro (верификация ошибок).

Архитектура:
  [PyMuPDF local extract] → upload_workers → active_queue → inference_workers → results → SQLite

Изменения v10.2 (fixes + smart routing):
  • FIX: RESULTS_DIR теперь динамический (results/<mode>), не захардкожен на "flash"
  • FIX: estimate_cost() — убрано деление на ноль (total_rpm=0 → inf)
  • FIX: распаковка error-сообщений в inference worker (item[4] был key_id вместо ошибки)
  • FIX: active_queue maxsize 50 → 200 (предотвращение дедлока upload-потоков)
  • FIX: local_text для промпта 15k → 80k символов (охват крупных документов)
  • FIX: предупреждение когда фильтр flash_v25/pro_v25 даёт пустую очередь
  • FIX: имена моделей исправлены на существующие
  • NEW: Роутинг по типу документа:
        key1 → текстовые документы (спецификации, ПЗ, письма, ведомости)
        key2 → чертежи и схемы (КЖ, планы, разрезы, принципиальные схемы)
        при недоступности предпочтительного ключа — fallback на любой свободный

Использование:
  python smart_parser_v10.py --mode flash --tier free --limit 500
  python smart_parser_v10.py --mode flash --tier paid --limit 2000
  python smart_parser_v10.py --mode pro --limit 100
  python smart_parser_v10.py --dry-run --limit 1000
  python smart_parser_v10.py --mode flash --tier paid --duration 60
  python smart_parser_v10.py --mode flash_v25 --tier paid --reset-db
  python smart_parser_v10.py --mode pro_v25 --pattern "%LH%" --tier paid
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
from queue import Queue, Empty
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

load_dotenv(os.path.join(os.getcwd(), '01.Парсинг', 'cloud', '.env'))

TG_TOKEN   = os.getenv("TELEGRAM_MANAGER_TOKEN")
TG_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

# ─── API Ключи ─────────────────────────────────────────────────────────────────
# doc_type: "text"    → спецификации, ПЗ, письма, акты, ведомости
# doc_type: "drawing" → чертежи, схемы, КЖ, планы
API_KEYS = [
    {
        "id":       "key1_laptop",
        "key":      os.getenv("GEMINI_API_KEY"),
        "name":     "Аккаунт 1 (Ноутбук)",
        "doc_type": "text",
    },
    # {"id": "key2_pc", "key": os.getenv("GEMINI_API_KEY_2"), "name": "Аккаунт 2", "doc_type": "text"},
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
# ВАЖНО: имена моделей меняются. Если 404 — проверь актуальный список:
#   python -c "from google import genai; c=genai.Client(api_key='KEY'); [print(m.name) for m in c.models.list()]"
# Или: https://ai.google.dev/gemini-api/docs/models
# Актуальные (проверено ~2025): gemini-2.0-flash, gemini-2.0-flash-exp,
#   gemini-1.5-pro, gemini-2.5-pro-preview-05-06
MODEL_PROFILES = {
    "flash": {
        "model": "gemini-2.0-flash",          # если 404 → попробуй gemini-2.0-flash-exp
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
        "model": "gemini-2.5-flash",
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
        "model": "gemini-2.5-pro",            # FIX: исправлено с несуществующего "gemini-3.1-pro-preview"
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
        "model": "gemini-2.5-pro",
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

# FIX: RESULTS_DIR устанавливается в main() динамически — не захардкожен
RESULTS_DIR: Path = PROJECT_ROOT / "results" / "flash"   # placeholder

TABLE_NAME = "parsing_history"

# ─── Лимиты ───────────────────────────────────────────────────────────────────
DEFAULT_SESSION_LIMIT    = 500
MIN_FULLTEXT_LENGTH      = 50
MAX_LOCAL_TEXT_IN_PROMPT = 80_000   # FIX: было 15_000
MAX_CHARS_FOR_FLASH      = 1_000_000
KEY_COOLDOWN_SEC         = 30


# ─── Промпты ──────────────────────────────────────────────────────────────────

PROMPT_FLASH = """Ты — эксперт по извлечению данных для ГРАФОВОЙ БД АЭС.

ЗАДАЧА:
1. Извлеки АБСОЛЮТНО ВЕСЬ текст из документа (full_text).
2. Найди все KKS-коды оборудования и кабелей.
3. ИЗВЛЕКИ ПРОСТРАНСТВЕННЫЕ ПРИВЯЗКИ: номера помещений, строительные оси, ряды, высотные отметки.
4. ДЛЯ КАБЕЛЬНЫХ ЖУРНАЛОВ И СХЕМ: Извлеки связи "Откуда" -> "Куда" и параметры кабеля.

Верни ответ ТОЛЬКО валидным JSON. Никакого текста вне JSON.

Формат:
{
  "full_text": "полный текст документа без пропусков",
  "kks_codes": [
    {
      "code": "KKS-код",
      "description": "описание",
      "room": "номер помещения или null",
      "coordinates": "оси/ряды на чертеже или null"
    }
  ],
  "cable_connections": [
    {
      "cable_kks": "KKS кабеля",
      "from_unit": "откуда",
      "from_room": "помещение откуда",
      "to_unit": "куда",
      "to_room": "помещение куда",
      "cable_spec": "марка, сечение, жилы",
      "routing": "трасса/лотки"
    }
  ],
  "spatial_data": {
    "rooms_found": ["список помещений"],
    "axes_found": ["список осей/рядов"]
  },
  "metadata": {
    "title": "заголовок или null",
    "doc_number": "номер документа",
    "date": "дата или null",
    "type": "тип документа или null"
  },
  "confidence": 0.95
}

Правила:
1. full_text — ВЕСЬ текст, включая штамп, таблицы, примечания.
2. confidence: 1.0 = идеально, 0.5 = частично, 0.0 = нечитаемо.
3. Если документ пуст — confidence = 0.0.
"""

PROMPT_FLASH_WITH_LOCAL = """Ты — эксперт по извлечению данных для ГРАФОВОЙ БД АЭС.

Текст извлечён из PDF локально (может быть неполным):
---
{local_text}
---

Оригинальный документ приложен. Сравни и создай ПОЛНЫЙ результат.

Верни ТОЛЬКО валидный JSON:
{{
  "full_text": "полный текст без пропусков",
  "kks_codes": [
    {{
      "code": "KKS-код",
      "description": "описание",
      "room": "помещение или null",
      "coordinates": "оси/ряды или null"
    }}
  ],
  "cable_connections": [],
  "spatial_data": {{
    "rooms_found": ["список помещений"],
    "axes_found": ["список осей"]
  }},
  "metadata": {{
    "title": "заголовок или null",
    "doc_number": "номер документа",
    "date": "дата или null",
    "type": "тип документа или null"
  }},
  "confidence": 0.95
}}
"""

PROMPT_PRO_VERIFY = """Ты — старший инженер-эксперт. Проверь качество извлечения для Графовой БД.

JSON от предыдущего парсинга:
{previous_json}

Оригинальный документ приложен.

ЗАДАЧА:
1. Проверь KKS коды и их привязки к помещениям и осям.
2. Добавь пропущенные координаты и помещения.
3. Проверь кабельные связи — сечения, жилы.
4. Исправь ошибки OCR.

Верни ТОЛЬКО исправленный валидный JSON:
{{
  "full_text": "исправленный полный текст",
  "kks_codes": [{{...}}],
  "cable_connections": [{{...}}],
  "spatial_data": {{...}},
  "metadata": {{...}},
  "confidence": 0.98,
  "verification": {{
    "errors_found": 0,
    "corrections": ["..."]
  }}
}}
"""


# ══════════════════════════════════════════════════════════════════════════════
# ЛОГГЕР
# ══════════════════════════════════════════════════════════════════════════════

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("parser_v10.log", encoding="utf-8")
    ]
)
log = logging.getLogger("v10")


# ══════════════════════════════════════════════════════════════════════════════
# УТИЛИТЫ
# ══════════════════════════════════════════════════════════════════════════════

def send_tg(text: str):
    if not TG_TOKEN or not TG_CHAT_ID:
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
            json={"chat_id": TG_CHAT_ID, "text": f"🤖 [VAllround v10.2]\n{text}"},
            timeout=5
        )
    except requests.exceptions.RequestException as e:
        log.error(f"Telegram error: {e}")


def validate_model_name(client, model_name: str) -> str:
    """
    FIX #2: Проверяет что модель существует в API перед стартом.
    Если модель недоступна — выводит список доступных и предлагает замены.
    Возвращает model_name если всё OK, иначе кидает SystemExit.

    Замены если 404:
      gemini-2.5-flash  → gemini-2.0-flash → gemini-2.0-flash-exp
      gemini-2.5-pro    → gemini-1.5-pro   → gemini-2.0-pro-exp
    """
    FALLBACKS = {
        "gemini-2.5-flash":       ["gemini-2.0-flash",     "gemini-2.0-flash-exp"],
        "gemini-2.5-pro":         ["gemini-1.5-pro",       "gemini-2.0-pro-exp"],
        "gemini-2.0-flash":       ["gemini-2.0-flash-exp", "gemini-1.5-flash"],
        "gemini-2.0-flash-exp":   ["gemini-2.0-flash",     "gemini-1.5-flash"],
    }
    try:
        available = {m.name.replace("models/", "") for m in client.models.list()}
    except Exception as e:
        log.warning(f"⚠️ Не удалось получить список моделей: {e}. Продолжаем без проверки.")
        return model_name

    if model_name in available:
        log.info(f"✅ Модель подтверждена: {model_name}")
        return model_name

    # Модель не найдена — ищем замену
    log.error(f"❌ Модель '{model_name}' недоступна в API!")
    for fallback in FALLBACKS.get(model_name, []):
        if fallback in available:
            log.warning(f"🔄 Автозамена: {model_name} → {fallback}")
            return fallback

    # Нет замены — показываем что есть и падаем
    gemini_models = sorted(m for m in available if "gemini" in m)
    models_list = "\n  ".join(gemini_models[:20])
    log.error(f"Доступные gemini-модели:\n  {models_list}")
    log.error(
        f"Исправь model_name в MODEL_PROFILES['{model_name}'] на одну из доступных выше.\n"
        f"Или передай --mode с другим профилем."
    )
    sys.exit(1)


def clean_json_text(text: str) -> str:
    """Убирает markdown-обёртку ```json ... ``` из ответа модели."""
    if not text:
        raise ValueError("Пустой ответ от модели")
    txt = text.strip()
    if txt.startswith("```"):
        lines = txt.split("\n")
        lines = lines[1:-1] if lines[-1].strip() == "```" else lines[1:]
        txt = "\n".join(lines).strip()
    return txt


def parse_json_safe(text: str) -> dict:
    """Безопасный парсинг JSON с очисткой markdown."""
    cleaned = clean_json_text(text)
    try:
        data = json.loads(cleaned)
        if isinstance(data, list):
            return data[0] if data and isinstance(data[0], dict) else {}
        return data
    except json.JSONDecodeError:
        return {}


def pymupdf_extract_text(file_path: str) -> str:
    """Локальное извлечение текста через PyMuPDF (без API)."""
    if not PYMUPDF_AVAILABLE:
        return ""
    try:
        doc = fitz.open(file_path)
        parts = [page.get_text() for page in doc]
        doc.close()
        return "\n".join(parts).strip()
    except Exception as e:
        log.debug(f"PyMuPDF failed: {file_path}: {e}")
        return ""


def estimate_cost(num_files: int, profile: dict, num_keys: int, rpm_per_key: int) -> dict:
    """
    Оценка стоимости сессии.
    FIX: принимает rpm_per_key явно — больше нет деления на ноль.
    """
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


# ══════════════════════════════════════════════════════════════════════════════
# PER-KEY RATE LIMITER
# ══════════════════════════════════════════════════════════════════════════════

class PerKeyRateLimiter:
    """Rate limiter — не более rpm запросов/мин на каждый ключ. Cooldown при 429."""
    def __init__(self, key_ids: list, rpm_per_key: int):
        self.interval   = 60.0 / rpm_per_key if rpm_per_key > 0 else 0.1
        self.locks      = {kid: threading.Lock() for kid in key_ids}
        self.last_calls = {kid: 0.0 for kid in key_ids}
        self.cooldowns  = {kid: 0.0 for kid in key_ids}

    def wait(self, key_id: str):
        lock = self.locks.get(key_id)
        if not lock:
            return
        with lock:
            now = time.time()
            if now < self.cooldowns[key_id]:
                sleep_time = self.cooldowns[key_id] - now
                log.warning(f"🕐 Ключ {key_id} в cooldown, жду {sleep_time:.0f}с...")
                time.sleep(sleep_time)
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
                log.warning(f"⏸️ Ключ {key_id} cooldown {seconds}с")

    def is_in_cooldown(self, key_id: str) -> bool:
        lock = self.locks.get(key_id)
        if lock:
            with lock:
                return time.time() < self.cooldowns[key_id]
        return False


# ══════════════════════════════════════════════════════════════════════════════
# CLIENT POOL — умный роутинг по типу документа
# ══════════════════════════════════════════════════════════════════════════════

class GeminiClientPool:
    """
    Пул клиентов с роутингом:
      key1 (doc_type=text)    → текстовые документы
      key2 (doc_type=drawing) → чертежи

    Логика get_for_type():
      1. Ищем свободный ключ нужного типа
      2. Fallback: любой свободный ключ (не простаиваем!)
      3. Если все в cooldown → берём нужный (подождёт в rate_limiter)
    """
    def __init__(self, api_keys: list):
        self.clients   = []
        self.key_ids   = []
        self.doc_types = {}
        self.index     = 0
        self.lock      = threading.Lock()

        for ki in api_keys:
            client = genai.Client(api_key=ki["key"])
            self.clients.append(client)
            self.key_ids.append(ki["id"])
            self.doc_types[ki["id"]] = ki.get("doc_type", "text")
            log.info(f"🔑 {ki['name']} ({ki['id']}) → {ki.get('doc_type','text')}")

    def get_for_type(self, doc_type: str, rate_limiter: PerKeyRateLimiter) -> tuple:
        """Возвращает (client, key_id) с учётом предпочтительного типа."""
        with self.lock:
            # 1. Предпочтительный свободный
            for i, kid in enumerate(self.key_ids):
                if self.doc_types.get(kid) == doc_type and not rate_limiter.is_in_cooldown(kid):
                    return self.clients[i], kid
            # 2. Любой свободный
            for i, kid in enumerate(self.key_ids):
                if not rate_limiter.is_in_cooldown(kid):
                    log.debug(f"🔀 Fallback [{doc_type}] → {kid}")
                    return self.clients[i], kid
            # 3. Предпочтительный (в cooldown — подождёт)
            for i, kid in enumerate(self.key_ids):
                if self.doc_types.get(kid) == doc_type:
                    return self.clients[i], kid
            return self.clients[0], self.key_ids[0]

    def get_next(self, rate_limiter: PerKeyRateLimiter) -> tuple:
        """Round-robin без учёта типа (для upload)."""
        with self.lock:
            for _ in range(len(self.clients)):
                idx    = self.index
                self.index = (self.index + 1) % len(self.clients)
                kid = self.key_ids[idx]
                if not rate_limiter.is_in_cooldown(kid):
                    return self.clients[idx], kid
            idx = self.index % len(self.clients)
            self.index = (idx + 1) % len(self.clients)
            return self.clients[idx], self.key_ids[idx]

    def __len__(self):
        return len(self.clients)


# ══════════════════════════════════════════════════════════════════════════════
# SESSION COUNTER
# ══════════════════════════════════════════════════════════════════════════════

class SessionCounter:
    def __init__(self, limit: int):
        self.count              = 0
        self.errors             = 0
        self.limit              = limit
        self.total_tokens       = 0
        self.consecutive_errors = 0
        self.consecutive_429s   = 0
        self.text_count         = 0
        self.drawing_count      = 0
        self.lock               = threading.Lock()

    def increment(self, is_error=False, tokens=0, doc_type="text") -> int:
        with self.lock:
            self.count += 1
            if is_error:
                self.errors += 1
                self.consecutive_errors += 1
            else:
                self.consecutive_errors = 0
            self.total_tokens += tokens
            if doc_type == "drawing":
                self.drawing_count += 1
            else:
                self.text_count += 1
            return self.count

    def mark_429(self):
        with self.lock:
            self.consecutive_429s += 1
            return self.consecutive_429s

    def reset_429(self):
        with self.lock:
            self.consecutive_429s = 0

    def reached_limit(self) -> bool:
        with self.lock:
            return self.count >= self.limit or self.consecutive_errors >= 20

    def stats(self) -> tuple:
        with self.lock:
            return self.count, self.errors, self.total_tokens, self.text_count, self.drawing_count


# ══════════════════════════════════════════════════════════════════════════════
# UPLOAD WORKER
# ══════════════════════════════════════════════════════════════════════════════

def upload_worker(
    upload_queue: Queue,
    active_queue: Queue,
    pool: GeminiClientPool,
    rate_limiter: PerKeyRateLimiter,
    counter: SessionCounter,
    worker_id: int,
    shutdown_event: threading.Event,
    profile: dict
):
    """
    Загружает файлы в Gemini File API.
    Определяет тип документа (text/drawing) и передаёт его дальше.
    PyMuPDF извлекает текст локально до API-запроса.
    Retry upload 3 раза.
    """
    tag = f"[U{worker_id}]"

    while not shutdown_event.is_set():
        if counter.reached_limit():
            break

        try:
            file_path = upload_queue.get(timeout=3)
        except Empty:
            if upload_queue.empty():
                break
            continue

        if file_path is None:
            break

        doc_type = detect_doc_type(file_path)

        if not os.path.exists(file_path):
            log.error(f"❌ {tag} Не найден: {file_path}")
            # FIX: 7 элементов во всех сообщениях для консистентной распаковки
            active_queue.put(("error", file_path, None, None, None, "File not found locally", doc_type))
            continue

        if os.path.getsize(file_path) == 0:
            log.warning(f"⚠️ {tag} Пустой: {file_path}")
            active_queue.put(("error", file_path, None, None, None, "Empty file (0 bytes)", doc_type))
            continue

        local_text    = pymupdf_extract_text(file_path)
        has_local     = len(local_text) > MIN_FULLTEXT_LENGTH

        if has_local:
            log.info(f"📄 {tag} PyMuPDF: {len(local_text):,} символов | [{doc_type}] {os.path.basename(file_path)}")

        if "flash" in profile["model"] and len(local_text) > MAX_CHARS_FOR_FLASH:
            log.warning(f"⚠️ {tag} Слишком большой для Flash ({len(local_text):,} chars)")
            active_queue.put(("error", file_path, None, None, None, f"Too large (>{MAX_CHARS_FOR_FLASH} chars)", doc_type))
            continue

        # FIX #1: upload использует ТОТ ЖЕ ключ что и inference для этого типа документа.
        # Gemini Files API хранит файлы внутри проекта (аккаунта) —
        # ключ из другого аккаунта вернёт 403/404.
        client, key_id = pool.get_for_type(doc_type, rate_limiter)
        uploaded = None

        for attempt in range(3):
            try:
                uploaded = client.files.upload(file=file_path)
                log.info(f"📤 {tag} [{doc_type}] {os.path.basename(file_path)} → ключ {key_id} (аккаунт совпадёт с inference)")
                time.sleep(random.uniform(0.1, 0.5))
                break
            except Exception as e:
                wait_time = 5 * (attempt + 1)
                log.warning(f"⚠️ {tag} Upload {attempt+1}/3 failed: {e}. Жду {wait_time}s...")
                time.sleep(wait_time)

        if uploaded:
            active_queue.put(("ready", file_path, uploaded, client, key_id, local_text, doc_type))
        else:
            log.error(f"❌ {tag} Upload failed 3/3: {os.path.basename(file_path)}")
            active_queue.put(("error", file_path, None, None, None, "Upload failed after 3 retries", doc_type))


# ══════════════════════════════════════════════════════════════════════════════
# INFERENCE WORKER
# ══════════════════════════════════════════════════════════════════════════════

def inference_worker(
    active_queue: Queue,
    result_queue: Queue,
    upload_queue: Queue,
    model_name: str,
    profile: dict,
    rate_limiter: PerKeyRateLimiter,
    counter: SessionCounter,
    pool: GeminiClientPool,
    qm,
    worker_id: int,
    shutdown_event: threading.Event,
    upload_queue_done: threading.Event
):
    """
    Отправляет запрос к модели.
    Выбирает ключ по типу документа (text → key1, drawing → key2).
    Retry при 500/503, cooldown при 429.
    """
    tag = f"[I{worker_id}]"

    while not shutdown_event.is_set():
        if counter.reached_limit():
            break

        try:
            item = active_queue.get(timeout=5)
        except Empty:
            if upload_queue_done.is_set() and active_queue.empty():
                break
            continue

        if item is None:
            break

        # ── Распаковка — FIX: все 7 элементов ────────────────────────────────
        # ("ready"/"error", file_path, uploaded_file, client, key_id, payload, doc_type)
        msg_type        = item[0]
        file_path       = item[1]
        uploaded_file   = item[2]
        upload_client   = item[3]   # клиент который загружал файл
        upload_key_id   = item[4]   # ключ загрузки
        payload         = item[5]   # local_text (ready) или error_msg (error)
        doc_type        = item[6] if len(item) > 6 else "text"

        base_name = os.path.basename(file_path)

        # ── Ошибка upload ─────────────────────────────────────────────────────
        if msg_type == "error":
            # FIX: payload — это текст ошибки, не key_id
            error_msg = payload
            log.error(f"❌ {tag} Upload error [{base_name}]: {error_msg}")
            result_queue.put(("db", file_path, "ERROR", error_msg, ""))
            counter.increment(is_error=True, doc_type=doc_type)
            continue

        local_text = payload if isinstance(payload, str) else ""

        try:
            # FIX #1: используем ТОТЖЕ клиент и ключ что загружал файл.
            # Gemini Files API хранит файлы внутри проекта (аккаунта) —
            # ключ из другого аккаунта вернёт 403/404.
            # upload_worker уже выбрал правильный ключ через get_for_type().
            client = upload_client
            key_id = upload_key_id
            log.info(f"🎯 {tag} [{doc_type}] → ключ {key_id} (совпадает с upload)")

            # ── QuotaManager ──────────────────────────────────────────────────
            if qm:
                model_type = "flash" if "flash" in model_name.lower() else "pro"
                remaining  = qm.get_remaining(key_id, model_type)
                if remaining <= 0:
                    log.warning(f"🛑 {tag} Квоты исчерпаны: {key_id}/{model_type}")
                    result_queue.put(("alert", f"🛑 Квоты исчерпаны: {key_id}/{model_type}"))
                    upload_queue.put(file_path)
                    if uploaded_file and upload_client:
                        try:
                            upload_client.files.delete(name=uploaded_file.name)
                        except Exception as e:
                            log.debug(f"File deletion failed: {e}")
                    continue

            # ── Ждём ACTIVE ───────────────────────────────────────────────────
            wait_secs = 2
            for i in range(profile["active_wait_iters"]):
                status = client.files.get(name=uploaded_file.name)
                if status.state.name in ("ACTIVE", "COMPLETED"):
                    break
                if status.state.name == "FAILED":
                    raise ValueError(f"File FAILED: {uploaded_file.name}")
                time.sleep(wait_secs)
                if i > 5:
                    wait_secs = min(5, wait_secs + 0.5)
            else:
                raise TimeoutError(f"Файл не стал ACTIVE за {profile['active_wait_iters']*3}s")

            # ── Rate limit ────────────────────────────────────────────────────
            rate_limiter.wait(key_id)

            # ── Выбор промпта ─────────────────────────────────────────────────
            has_local = len(local_text) > MIN_FULLTEXT_LENGTH
            if has_local:
                # FIX: было 15_000, теперь 80_000 — крупные документы покрываются
                truncated = local_text[:MAX_LOCAL_TEXT_IN_PROMPT]
                prompt    = PROMPT_FLASH_WITH_LOCAL.format(local_text=truncated)
            else:
                prompt = PROMPT_FLASH

            log.info(f"🧠 {tag} {base_name} | {model_name} | {key_id} | local: {'✓' if has_local else '✗'}")

            # ── Запрос с retry ────────────────────────────────────────────────
            response   = None
            last_error = None
            for attempt in range(2):
                try:
                    response = client.models.generate_content(
                        model=model_name,
                        contents=[uploaded_file, prompt],
                        config=types.GenerateContentConfig(
                            response_mime_type="application/json",
                            temperature=0,
                        ),
                    )
                    break
                except Exception as e:
                    last_error = e
                    if any(c in str(e) for c in ["500", "503", "DEADLINE", "UNAVAILABLE"]):
                        wt = 10 * (attempt + 1)
                        log.warning(f"⚠️ {tag} Retry {attempt+1}/2: {type(e).__name__}. Жду {wt}s...")
                        time.sleep(wt)
                        continue
                    raise

            if response is None:
                raise last_error or ValueError("No response after retries")

            if not response.text:
                raise ValueError("Пустой response.text")

            # ── Парсинг ───────────────────────────────────────────────────────
            data      = parse_json_safe(response.text)
            full_text = data.get("full_text", "")

            if not full_text:
                raise ValueError("JSON без full_text или оно пустое")

            if len(full_text) < MIN_FULLTEXT_LENGTH:
                data["confidence"] = min(data.get("confidence", 0), 0.3)
                log.warning(f"⚠️ {tag} Low quality: full_text={len(full_text)} chars")

            # ── Сохранение ────────────────────────────────────────────────────
            data["source_file"]     = file_path
            data["parsed_at"]       = datetime.now().strftime('%Y-%m-%dT%H:%M:%S')
            data["model_used"]      = model_name
            data["parser_version"]  = "v10.2"
            data["local_text_used"] = has_local
            data["doc_type"]        = doc_type
            data["key_used"]        = key_id

            filename_clean = Path(base_name).stem
            res_json = RESULTS_DIR / f"{filename_clean}.json"
            res_txt  = RESULTS_DIR / f"{filename_clean}.txt"

            with open(res_json, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            with open(res_txt, "w", encoding="utf-8") as f:
                f.write(full_text)

            # ── Токены ────────────────────────────────────────────────────────
            tokens_used = 0
            if hasattr(response, 'usage_metadata') and response.usage_metadata:
                tokens_used = getattr(response.usage_metadata, 'total_token_count', 5000)
            if tokens_used == 0:
                tokens_used = 5000

            if qm:
                mt = "flash" if "flash" in model_name.lower() else "pro"
                qm.consume(key_id, mt, tokens=tokens_used, script_name="smart_parser_v10.py")

            result_queue.put(("db", file_path, "SUCCESS", "", str(res_json)))
            counter.reset_429()
            count = counter.increment(tokens=tokens_used, doc_type=doc_type)
            log.info(
                f"✅ {tag} [{count}/{counter.limit}] {base_name} "
                f"| conf: {data.get('confidence','?')} | {tokens_used} tok | [{doc_type}]→{key_id}"
            )

            time.sleep(random.uniform(*profile["sleep_range"]))

        except Exception as e:
            err_name = type(e).__name__
            reason   = f"{err_name}: {str(e)[:200]}"

            if "ResourceExhausted" in err_name or "429" in str(e):
                c_429 = counter.mark_429()
                log.warning(f"🛑 {tag} 429 [{key_id}] (подряд: {c_429}). Cooldown {KEY_COOLDOWN_SEC}s")
                rate_limiter.set_cooldown(key_id, KEY_COOLDOWN_SEC)
                if c_429 >= len(API_KEYS) * 2:
                    msg_stop = f"🛑🛑🛑 429 на всех ключах ({c_429} подряд). Остановка."
                    log.critical(msg_stop)
                    result_queue.put(("alert", msg_stop))
                    result_queue.put("PANIC_STOP")
                upload_queue.put(file_path)
            else:
                log.error(f"❌ {tag} {base_name}: {reason}")
                result_queue.put(("db", file_path, "ERROR", reason, ""))
                counter.increment(is_error=True, doc_type=doc_type)

        finally:
            if uploaded_file and upload_client:
                try:
                    upload_client.files.delete(name=uploaded_file.name)
                except Exception as e:
                    log.debug(f"File deletion failed: {e}")


# ══════════════════════════════════════════════════════════════════════════════
# МОНИТОР
# ══════════════════════════════════════════════════════════════════════════════

def monitor_thread(
    result_queue: Queue,
    total_pending: int,
    start_time: float,
    duration_min: int,
    counter: SessionCounter,
    shutdown_event: threading.Event
):
    """SQLite + Telegram. Буфер 20 записей. TG каждые 100 файлов или 5 минут."""
    conn   = sqlite3.connect(str(DB_PATH))
    cursor = conn.cursor()
    cursor.execute("PRAGMA journal_mode=WAL;")

    processed = 0
    errors     = 0
    batch      = 0
    last_commit = time.time()
    last_tg     = time.time()

    while True:
        if duration_min > 0 and (time.time() - start_time) > (duration_min * 60):
            send_tg(f"⏰ Таймер {duration_min} мин истёк. Остановка.")
            shutdown_event.set()

        try:
            msg = result_queue.get(timeout=10)
        except Empty:
            if batch > 0:
                conn.commit()
                batch = 0
            continue

        if msg == "STOP":
            if batch > 0:
                conn.commit()
            break

        if msg == "PANIC_STOP":
            log.critical("PANIC_STOP: сохраняю буфер.")
            if batch > 0:
                conn.commit()
            shutdown_event.set()
            break

        msg_type = msg[0]

        if msg_type == "db":
            _, file_path, status, error_msg, json_path = msg
            try:
                now = time.strftime('%Y-%m-%d %H:%M:%S')
                cursor.execute(
                    f"UPDATE {TABLE_NAME} SET "
                    f"status=?, error_message=?, parser_version='v10.2', "
                    f"json_output_path=?, last_scanned=? WHERE file_path=?",
                    (status, error_msg, str(json_path), now, file_path)
                )
                batch     += 1
                processed += 1
                if status == "ERROR":
                    errors += 1

                if batch >= 20 or (time.time() - last_commit) > 30:
                    conn.commit()
                    batch = 0
                    last_commit = time.time()

                now_ts = time.time()
                if processed % 100 == 0 or (now_ts - last_tg) > 300:
                    elapsed = now_ts - start_time
                    speed   = processed / (elapsed / 60) if elapsed > 0 else 0
                    pct     = round(processed / total_pending * 100, 1) if total_pending > 0 else 0
                    eta     = round((total_pending - processed) / speed) if speed > 0 else "?"
                    _, _, _, tc, dc = counter.stats()

                    msg_text = (
                        f"📊 {processed}/{total_pending} ({pct}%)\n"
                        f"❌ Ошибок: {errors}\n"
                        f"⚡ {speed:.1f} файлов/мин | ETA: ~{eta} мин\n"
                        f"📄 Текстов: {tc} | 🖼 Чертежей: {dc}"
                    )
                    log.info(msg_text.replace("\n", " | "))
                    send_tg(msg_text)
                    last_tg = now_ts

            except Exception as e:
                log.error(f"⚠️ БД ошибка: {e}")

        elif msg_type == "alert":
            send_tg(msg[1])

    conn.close()
    log.info(f"📊 Итого: {processed} обработано, {errors} ошибок")


# ══════════════════════════════════════════════════════════════════════════════
# MAIN
# ══════════════════════════════════════════════════════════════════════════════

def main():
    parser = argparse.ArgumentParser(description="VAllround Parser v10.2")
    parser.add_argument("--mode",     choices=["flash","flash_v25","pro","pro_v25"], default="flash")
    parser.add_argument("--tier",     choices=["free","paid"], default="free")
    parser.add_argument("--limit",    type=int, default=DEFAULT_SESSION_LIMIT)
    parser.add_argument("--statuses", nargs="+", default=["pending","ERROR","TIMEOUT"])
    parser.add_argument("--duration", type=int, default=0, help="Стоп через N минут (0=без лимита)")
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
    upload_workers  = tier_config["upload"]
    inference_workers = tier_config["inference"]

    # FIX: RESULTS_DIR динамический — results/<mode>
    global RESULTS_DIR
    RESULTS_DIR = PROJECT_ROOT / "results" / mode
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)

    if not API_KEYS:
        log.error("❌ Нет API ключей! Проверьте .env")
        sys.exit(1)

    log.info(f"🔑 Ключей: {len(API_KEYS)}")
    for k in API_KEYS:
        log.info(f"   {k['name']} ({k['id']}) → тип: {k.get('doc_type','text')}")
    log.info(f"📁 Результаты: {RESULTS_DIR}")
    log.info(f"📄 PyMuPDF: {'✓' if PYMUPDF_AVAILABLE else '✗ pip install pymupdf'}")

    # ── FIX #2: Валидация модели до старта ────────────────────────────────────
    # Создаём временный клиент первого ключа для проверки списка моделей.
    # Это дешёвый вызов — лучше упасть здесь с внятным сообщением, чем
    # на 1000-м файле с 404 и потерей уже потраченных токенов.
    log.info(f"🔍 Проверка модели '{model_name}' в API...")
    _check_client = genai.Client(api_key=API_KEYS[0]["key"])
    model_name = validate_model_name(_check_client, model_name)
    # Обновляем профиль если автозамена сработала
    profile["model"] = model_name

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

    # FIX: внятное предупреждение для пустой очереди при v25-фильтрах
    if not pending_paths:
        if mode in ("flash_v25", "pro_v25"):
            log.warning(
                f"⚠️ Очередь пуста для режима '{mode}'.\n"
                f"   flash_v25 ищет файлы с .S00/.V00 в пути.\n"
                f"   pro_v25 ищет все остальные.\n"
                f"   Статусы: {args.statuses}. Проверьте что такие файлы есть в БД."
            )
        else:
            log.info("🎉 Очередь пуста!")
        sys.exit(0)

    if len(pending_paths) > args.limit:
        pending_paths = pending_paths[:args.limit]

    # Пропуск уже готовых (по содержимому JSON)
    filtered_paths = []
    skipped = 0
    for fp in pending_paths:
        rj = RESULTS_DIR / f"{Path(os.path.basename(fp)).stem}.json"
        if rj.exists():
            try:
                with open(rj, encoding="utf-8") as f:
                    ex = json.load(f)
                if ex.get("full_text") and len(ex["full_text"]) > 100:
                    skipped += 1
                    continue
            except Exception as e:
                log.warning(f"Failed to load existing result {rj}: {e}")
        filtered_paths.append(fp)

    if skipped:
        log.info(f"⏭️ Пропущено {skipped} (уже готовы)")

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
        print("DRY RUN")
        print("="*60)
        print(cost_msg)
        print("\nРоутинг ключей:")
        for k in API_KEYS:
            print(f"  {k['id']} → {k.get('doc_type','text')}")
        print("\nПервые 5 файлов:")
        for fp in filtered_paths[:5]:
            sz = os.path.getsize(fp) if os.path.exists(fp) else 0
            dt = detect_doc_type(fp)
            lc = len(pymupdf_extract_text(fp)) if PYMUPDF_AVAILABLE and os.path.exists(fp) else 0
            print(f"  [{dt:7s}] {os.path.basename(fp)} ({sz:,}B / local:{lc:,}ch)")
        print("="*60)
        sys.exit(0)

    # ── Инициализация ──────────────────────────────────────────────────────────
    # FIX: события создаём здесь, а не на уровне модуля — безопасный повторный запуск
    shutdown_event    = threading.Event()
    upload_queue_done = threading.Event()

    def _sig(sig, frame):
        log.warning("⚠️ Сигнал завершения. Graceful shutdown...")
        shutdown_event.set()

    signal.signal(signal.SIGINT,  _sig)
    signal.signal(signal.SIGTERM, _sig)

    pool         = GeminiClientPool(API_KEYS)
    key_ids      = [k["id"] for k in API_KEYS]
    rate_limiter = PerKeyRateLimiter(key_ids, rpm_per_key)
    counter      = SessionCounter(total_pending)
    qm           = QuotaManager() if QuotaManager else None

    upload_queue = Queue()
    active_queue = Queue(maxsize=200)   # FIX: было 50, теперь 200
    result_queue = Queue()

    for fp in filtered_paths:
        upload_queue.put(fp)

    start_time = time.time()

    start_msg = (
        f"🚀 Старт v10.2\n"
        f"Режим: {mode} | Тир: {tier.upper()} | Модель: {model_name}\n"
        f"Файлов: {total_pending} (📄{tc_q} текстов / 🖼{dc_q} чертежей)\n"
        f"Ключей: {len(API_KEYS)} | U/I воркеров: {upload_workers}/{inference_workers}\n"
        f"PyMuPDF: {'✓' if PYMUPDF_AVAILABLE else '✗'} | "
        f"Таймер: {args.duration if args.duration > 0 else 'Нет'} мин\n"
        f"~${cost['est_total_cost']:.4f}"
    )
    log.info(start_msg.replace("\n", " | "))
    send_tg(start_msg)

    # ── Потоки ─────────────────────────────────────────────────────────────────
    threads = []

    mon = threading.Thread(
        target=monitor_thread,
        args=(result_queue, total_pending, start_time, args.duration, counter, shutdown_event),
        daemon=True
    )
    mon.start()

    for i in range(upload_workers):
        t = threading.Thread(
            target=upload_worker,
            args=(upload_queue, active_queue, pool, rate_limiter, counter, i+1, shutdown_event, profile)
        )
        t.start()
        threads.append(("upload", t))

    for i in range(inference_workers):
        t = threading.Thread(
            target=inference_worker,
            args=(active_queue, result_queue, upload_queue, model_name, profile,
                  rate_limiter, counter, pool, qm, i+1, shutdown_event, upload_queue_done)
        )
        t.start()
        threads.append(("inference", t))

    # Upload ждём первыми
    for role, t in threads:
        if role == "upload":
            t.join()
    upload_queue_done.set()
    log.info("📤 Upload workers завершены")

    for role, t in threads:
        if role == "inference":
            t.join()
    log.info("🧠 Inference workers завершены")

    # ── Финал ──────────────────────────────────────────────────────────────────
    elapsed = time.time() - start_time
    cnt, err, total_tok, tc, dc = counter.stats()
    speed    = cnt / (elapsed / 60) if elapsed > 0 else 0
    real_cost = (
        (total_tok / 1_000_000) * profile["price_per_million_input"]
        + (total_tok * 0.3 / 1_000_000) * profile["price_per_million_output"]
    )

    final_msg = (
        f"🏁 Готово!\n"
        f"Обработано: {cnt} (📄{tc} / 🖼{dc})\n"
        f"Ошибок: {err}\n"
        f"Время: {elapsed/60:.1f} мин | Скорость: {speed:.1f} ф/мин\n"
        f"Токенов: {total_tok:,} | Стоимость: ~${real_cost:.4f}"
    )
    result_queue.put(("alert", final_msg))
    result_queue.put("STOP")
    mon.join()
    log.info(final_msg.replace("\n", " | "))


if __name__ == "__main__":
    main()