#!/usr/bin/env python3
"""
quota_bridge.py — Мостик для визуализации и управления обменом квот
==================================================================
Автор: Opus (Antigravity)
Дата: 2026-03-19

Этот скрипт позволяет:
  1. Видеть текущее состояние "обменного пула" (сколько занято у Julie).
  2. Вручную сбрасывать или корректировать лимиты обмена.
  3. Генерировать отчёт для Cockpit Dashboard.
"""

import sys
import os
from pathlib import Path
from datetime import datetime

# Добавляем путь к cloud-модулям
SCRIPT_DIR = Path(__file__).parent.resolve()
sys.path.insert(0, str(SCRIPT_DIR))

try:
    from quota_manager import QuotaManager, SHARED_KEY_ID
except ImportError:
    print("❌ Ошибка: quota_manager.py не найден в текущей директории.")
    sys.exit(1)

def show_bridge_status():
    qm = QuotaManager()
    stats = qm.get_stats()
    
    print("=" * 60)
    print(f"🌉 VAllround Quota Bridge Status | {stats['date']}")
    print("=" * 60)
    
    pool = stats.get("exchange_pool", 0)
    total_spent = stats.get("total_spent_usd", 0.0)
    limit = stats.get("budget_limit_usd", 0.0)
    
    print(f"💰 Общий расход: ${total_spent:.2f} / ${limit:.2f}")
    print(f"🔄 Изъято из пула {SHARED_KEY_ID} (Julie): {pool} запросов")
    print("-" * 60)
    
    print("Статус участников обмена:")
    for kid, info in stats["models"].items():
        if info["is_free"]:
            status = "🔴 BUDGET REACHED" if info["spent_usd"] >= info["budget_usd"] else "✅ ACTIVE"
            symbol = "🔄 (на обмене)" if info["spent_usd"] >= info["budget_usd"] and pool > 0 else "  "
            print(f"  {symbol} {kid:8}: {status:15} | Расход: ${info['spent_usd']:.2f} / ${info['budget_usd']:.2f}")
        elif kid == SHARED_KEY_ID:
            print(f"  ⭐ {kid:8} (DONOR): Осталось {info['remaining_rpd']} запросов | Бюджет: ${info['spent_usd']:.2f} / ${info['budget_usd']:.2f}")

def reset_exchange_pool():
    qm = QuotaManager()
    qm.doc_ref.update({"exchange_pool": 0})
    print("✅ Обменный пул сброшен в ноль.")

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--reset":
        reset_exchange_pool()
    else:
        show_bridge_status()
