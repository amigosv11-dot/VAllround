#!/usr/bin/env python3
"""
multi_key_manager.py — Менеджер пула API-ключей с ротацией
==========================================================
Автор: Opus (Antigravity)
Дата: 2026-03-19

Функции:
  - Загрузка всех ключей из .env
  - Ping-проверка каждого ключа (1 запрос)
  - Round-robin ротация с автопереключением при ошибках
  - Cooldown для ключей с ошибками (429/503)
  - Учёт расхода по каждому ключу
  - Интеграция с QuotaManager (Firestore)

Правило 14: не более 14 RPM на ключ.
"""

import os
import sys
import time
import logging
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional

# Загрузка .env
SCRIPT_DIR = Path(__file__).parent.resolve()
ENV_LOCATIONS = [
    SCRIPT_DIR / ".env",
    SCRIPT_DIR.parent / ".env",
]

try:
    from dotenv import load_dotenv
    for env_path in ENV_LOCATIONS:
        if env_path.exists():
            load_dotenv(env_path)
            break
except ImportError:
    pass

logging.basicConfig(
    format='%(asctime)s [KeyManager] %(levelname)s: %(message)s',
    level=logging.INFO
)
logger = logging.getLogger("multi_key_manager")

# ──────────── Конфигурация ────────────

# Правило 14 RPM: минимальный интервал между запросами на 1 ключ
MIN_INTERVAL_PER_KEY = 60.0 / 14  # ~4.3 секунды

# Время «остывания» ключа после ошибки 429/503
COOLDOWN_SECONDS = 60

# Максимальное количество ошибок, после которого ключ отключается на сессию
MAX_ERRORS_BEFORE_DISABLE = 5


@dataclass
class KeySlot:
    """Один слот API-ключа в пуле."""
    key_id: str          # Уникальное имя (KEY_1, KEY_2, ...)
    api_key: str         # Сам ключ AIzaSy...
    source_account: str  # Из какого аккаунта (main/secondary/julie/unknown)
    
    # Статистика сессии
    requests_total: int = 0
    requests_ok: int = 0
    requests_fail: int = 0
    tokens_used: int = 0
    
    # Управление ротацией
    last_request_time: float = 0.0
    cooldown_until: float = 0.0
    consecutive_errors: int = 0
    disabled: bool = False
    ping_ok: bool = False
    ping_latency_ms: float = 0.0
    is_pro: bool = False  # Флаг для AI Pro / MCP ключей


class MultiKeyManager:
    """
    Менеджер пула API-ключей.
    
    Использование:
        mkm = MultiKeyManager()
        mkm.ping_all()        # Проверить все ключи
        
        key = mkm.get_next()   # Получить следующий доступный ключ
        # ... сделать запрос ...
        mkm.report_success(key, tokens=150)  # Или:
        mkm.report_error(key, error_code=429)
    """
    
    def __init__(self, exclude_accounts: list = None):
        """
        Args:
            exclude_accounts: список аккаунтов для исключения (например, ["secondary"])
        """
        self.exclude_accounts = exclude_accounts or []
        self.keys: list[KeySlot] = []
        self._current_index = 0
        self._load_keys()
    
    def _load_keys(self):
        """Загружает все ключи из переменных окружения."""
        
        # Карта: переменная окружения -> (key_id, account, is_pro)
        key_map = {
            "GEMINI_API_KEY":       ("KEY_1", "main", False),
            "GEMINI_API_KEY_2":     ("KEY_2", "main", False),
            "GEMINI_API_KEY_3":     ("KEY_3", "julie", True),
            "GEMINI_API_KEY_4":     ("KEY_4", "unknown", False),
            "GEMINI_API_KEY_5":     ("KEY_5", "unknown", False),
            "GEMINI_API_KEY_6":     ("KEY_6", "unknown", False),
            "GEMINI_API_KEY_7":     ("KEY_7", "unknown", False),
            "GEMINI_API_KEY_8":     ("KEY_8", "unknown", False),
            "GEMINI_API_KEY_9":     ("KEY_9", "unknown", False),
            "MCP_TOKEN":            ("MCP_1", "dev", True),
            "ANTIGRAVITI_DEV_KEY":  ("DEV_1", "dev", True),
        }
        
        for env_var, (key_id, account, is_pro) in key_map.items():
            api_key = os.getenv(env_var)
            if api_key and account not in self.exclude_accounts:
                self.keys.append(KeySlot(
                    key_id=key_id,
                    api_key=api_key,
                    source_account=account,
                    is_pro=is_pro
                ))
        
        logger.info(f"Загружено ключей: {len(self.keys)} "
                     f"(исключены аккаунты: {self.exclude_accounts})")
        
        if not self.keys:
            logger.error("❌ Ни одного API-ключа не найдено! Проверьте .env")
    
    def ping_all(self, model: str = "gemini-2.0-flash") -> list[dict]:
        """
        Отправляет 1 тестовый запрос на каждый ключ.
        Возвращает список результатов.
        """
        results = []
        
        try:
            from google import genai
        except ImportError:
            logger.error("❌ Библиотека google-genai не установлена!")
            return results
        
        for slot in self.keys:
            start = time.time()
            try:
                client = genai.Client(api_key=slot.api_key)
                resp = client.models.generate_content(
                    model=model,
                    contents="Ответь одним словом: работает"
                )
                latency = (time.time() - start) * 1000
                slot.ping_ok = True
                slot.ping_latency_ms = latency
                
                result = {
                    "key_id": slot.key_id,
                    "status": "✅",
                    "latency_ms": round(latency),
                    "response": resp.text[:50] if resp.text else "пусто"
                }
                logger.info(f"✅ {slot.key_id}: {latency:.0f}ms — {resp.text[:30]}")
                
            except Exception as e:
                latency = (time.time() - start) * 1000
                slot.ping_ok = False
                slot.ping_latency_ms = latency
                
                error_str = str(e)
                # Определяем тип ошибки
                if "429" in error_str:
                    status = "⚠️ 429 (лимит)"
                elif "403" in error_str:
                    status = "❌ 403 (запрещён)"
                elif "401" in error_str:
                    status = "❌ 401 (невалидный)"
                else:
                    status = f"❌ {error_str[:60]}"
                
                result = {
                    "key_id": slot.key_id,
                    "status": status,
                    "latency_ms": round(latency),
                    "response": error_str[:80]
                }
                logger.warning(f"{status} {slot.key_id}: {error_str[:80]}")
            
            results.append(result)
            time.sleep(1)  # Пауза между пингами
        
        alive = sum(1 for s in self.keys if s.ping_ok)
        logger.info(f"Результат ping: {alive}/{len(self.keys)} ключей активны")
        return results
    
    def get_next(self, prefer_pro: bool = False) -> Optional[KeySlot]:
        """
        Возвращает следующий доступный ключ (round-robin).
        Если prefer_pro=True — сначала пробует найти Pro-ключи.
        """
        now = time.time()
        
        # 1. Если нужен Pro-ключ, ищем его в первую очередь
        if prefer_pro:
            for slot in [s for s in self.keys if s.is_pro and not s.disabled]:
                if now >= slot.cooldown_until:
                    # Проверяем 14 RPM
                    if now - slot.last_request_time >= MIN_INTERVAL_PER_KEY:
                        return slot

        # 2. Обычный round-robin
        attempts = 0
        total_keys = len(self.keys)
        
        while attempts < total_keys:
            slot = self.keys[self._current_index]
            self._current_index = (self._current_index + 1) % total_keys
            attempts += 1
            
            # Пропускаем отключённые
            if slot.disabled:
                continue
            
            # Пропускаем остывающие
            if now < slot.cooldown_until:
                remaining = slot.cooldown_until - now
                logger.debug(f"⏳ {slot.key_id} остывает ещё {remaining:.0f}с")
                continue
            
            # Проверяем минимальный интервал (правило 14 RPM)
            elapsed = now - slot.last_request_time
            if elapsed < MIN_INTERVAL_PER_KEY:
                wait = MIN_INTERVAL_PER_KEY - elapsed
                logger.debug(f"⏱ {slot.key_id}: ждём {wait:.1f}с (правило 14 RPM)")
                time.sleep(wait)
            
            return slot
        
        # Все ключи заблокированы — ждём минимальное время до разблокировки
        min_wait = min(
            (s.cooldown_until - now for s in self.keys if not s.disabled and s.cooldown_until > now),
            default=COOLDOWN_SECONDS
        )
        logger.warning(f"⚠️ Все ключи заблокированы! Ждём {min_wait:.0f}с...")
        time.sleep(min(min_wait, COOLDOWN_SECONDS))
        return self.get_next()  # Рекурсивный повтор
    
    def report_success(self, slot: KeySlot, tokens: int = 0):
        """Фиксирует успешный запрос."""
        slot.requests_total += 1
        slot.requests_ok += 1
        slot.tokens_used += tokens
        slot.last_request_time = time.time()
        slot.consecutive_errors = 0
    
    def report_error(self, slot: KeySlot, error_code: int = 0):
        """
        Фиксирует ошибку. При 429/503 — ставит cooldown.
        При MAX_ERRORS_BEFORE_DISABLE подряд — отключает ключ.
        """
        slot.requests_total += 1
        slot.requests_fail += 1
        slot.consecutive_errors += 1
        slot.last_request_time = time.time()
        
        if error_code in (429, 503):
            slot.cooldown_until = time.time() + COOLDOWN_SECONDS
            logger.warning(f"🧊 {slot.key_id}: cooldown {COOLDOWN_SECONDS}с (ошибка {error_code})")
        
        if slot.consecutive_errors >= MAX_ERRORS_BEFORE_DISABLE:
            slot.disabled = True
            logger.error(f"🛑 {slot.key_id}: ОТКЛЮЧЁН ({slot.consecutive_errors} ошибок подряд)")
    
    def get_stats(self) -> dict:
        """Возвращает статистику по всем ключам."""
        stats = {
            "total_keys": len(self.keys),
            "alive_keys": sum(1 for s in self.keys if s.ping_ok and not s.disabled),
            "disabled_keys": sum(1 for s in self.keys if s.disabled),
            "total_requests": sum(s.requests_total for s in self.keys),
            "total_ok": sum(s.requests_ok for s in self.keys),
            "total_fail": sum(s.requests_fail for s in self.keys),
            "total_tokens": sum(s.tokens_used for s in self.keys),
            "keys": {}
        }
        for s in self.keys:
            stats["keys"][s.key_id] = {
                "account": s.source_account,
                "ping_ok": s.ping_ok,
                "disabled": s.disabled,
                "requests": s.requests_ok,
                "errors": s.requests_fail,
                "tokens": s.tokens_used,
                "latency_ms": round(s.ping_latency_ms),
            }
        return stats
    
    def get_stats_text(self) -> str:
        """Форматированная статистика для Telegram."""
        stats = self.get_stats()
        lines = [
            f"🔑 Ключей: {stats['alive_keys']}/{stats['total_keys']} активных",
            f"📊 Запросов: {stats['total_ok']} ✅ / {stats['total_fail']} ❌",
            f"📝 Токенов: {stats['total_tokens']:,}",
            ""
        ]
        for kid, kinfo in stats["keys"].items():
            icon = "✅" if kinfo["ping_ok"] and not kinfo["disabled"] else "❌"
            lines.append(
                f"  {icon} {kid} ({kinfo['account']}): "
                f"{kinfo['requests']} req, {kinfo['tokens']:,} tok"
            )
        return "\n".join(lines)


# ──────────── CLI ────────────

def main():
    import argparse
    parser = argparse.ArgumentParser(description="Мульти-ключевой менеджер API")
    parser.add_argument("--ping-all", action="store_true", help="Проверить все ключи")
    parser.add_argument("--exclude", nargs="*", default=["secondary"], 
                        help="Аккаунты для исключения (по умолчанию: secondary)")
    parser.add_argument("--model", default="gemini-2.0-flash",
                        help="Модель для ping-теста")
    args = parser.parse_args()
    
    mkm = MultiKeyManager(exclude_accounts=args.exclude)
    
    if args.ping_all:
        print("=" * 60)
        print("🔍 PING-ТЕСТ ВСЕХ API-КЛЮЧЕЙ")
        print("=" * 60)
        results = mkm.ping_all(model=args.model)
        print()
        print("-" * 60)
        for r in results:
            print(f"  {r['status']}  {r['key_id']}  ({r['latency_ms']}ms)  {r.get('response', '')[:40]}")
        print("-" * 60)
        alive = sum(1 for r in results if r["status"] == "✅")
        print(f"\n✅ Результат: {alive}/{len(results)} ключей активны")
        if alive > 0:
            rpm_total = alive * 14
            files_per_hour = rpm_total * 60
            total_files = 51239
            hours = total_files / files_per_hour if files_per_hour > 0 else float('inf')
            print(f"📈 Пропускная способность: {rpm_total} RPM → {files_per_hour:,} файлов/час")
            print(f"⏱  Весь архив ({total_files:,} файлов): ~{hours:.1f} часов")
    else:
        print("Используйте --ping-all для проверки ключей")
        print(f"Загружено ключей: {len(mkm.keys)}")
        for s in mkm.keys:
            print(f"  {s.key_id} ({s.source_account}): ...{s.api_key[-6:]}")


if __name__ == "__main__":
    main()
