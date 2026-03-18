#!/usr/bin/env python3
"""
test_julie_pro.py — Проверка лимитов и работоспособности аккаунта Julie (AI Pro)
================================================================================
Автор: Opus (Antigravity)
Дата: 2026-03-19

Скрипт выполняет:
  1. Одиночный запрос через KEY_3 (Julie).
  2. Серию из 10 запросов для проверки RPM.
  3. Проверку списания квоты в QuotaManager.
"""

import os
import sys
import time
from pathlib import Path

# Добавляем путь к cloud-модулям
SCRIPT_DIR = Path(__file__).parent.resolve()
sys.path.insert(0, str(SCRIPT_DIR))

try:
    from dotenv import load_dotenv
    load_dotenv(SCRIPT_DIR / ".env")
except ImportError:
    pass

from quota_manager import QuotaManager

# Ключ Julie
JULIE_KEY = os.getenv("GEMINI_API_KEY_3")

def test_julie_single():
    print("🚀 Тест 1: Одиночный запрос к Gemini Pro (Julie)...")
    try:
        from google import genai
        client = genai.Client(api_key=JULIE_KEY)
        
        start = time.time()
        response = client.models.generate_content(
            model='gemini-2.0-pro',
            contents="Ты — Julie. Подтверди готовность к работе одним предложением."
        )
        latency = (time.time() - start) * 1000
        
        print(f"✅ Ответ получен ({latency:.0f}ms): {response.text.strip()}")
        
        # Списание квоты
        qm = QuotaManager()
        tokens = getattr(response.usage_metadata, 'total_token_count', 0) if response.usage_metadata else 0
        qm.consume("flash3", tokens=tokens)
        print(f"📊 Списано токенов: {tokens}")
        return True
    except Exception as e:
        print(f"❌ Ошибка: {e}")
        return False

def test_julie_batch(count=5):
    print(f"\n🚀 Тест 2: Пакетный запрос ({count} шт.) для проверки RPM...")
    success = 0
    for i in range(count):
        print(f"  Запрос {i+1}/{count}...", end=" ", flush=True)
        try:
            from google import genai
            client = genai.Client(api_key=JULIE_KEY)
            resp = client.models.generate_content(
                model='gemini-2.0-flash', # Используем Flash для быстроты теста
                contents="Ping"
            )
            print("✅ OK")
            success += 1
            # Пауза 2с между запросами (чтобы не убить RPM сразу)
            time.sleep(2)
        except Exception as e:
            print(f"❌ Ошибка: {e}")
            break
    
    print(f"📊 Итог: {success}/{count} успешно.")
    return success == count

if __name__ == "__main__":
    if not JULIE_KEY:
        print("❌ Ошибка: GEMINI_API_KEY_3 не найден в .env")
        sys.exit(1)
        
    print("=" * 60)
    print("🔍 ВЕРИФИКАЦИЯ АККАУНТА JULIE (AI PRO)")
    print("=" * 60)
    
    if test_julie_single():
        test_julie_batch(5)
    
    print("\n" + "=" * 60)
    print("🏁 ТЕСТ ЗАВЕРШЕН. Проверьте 'python quota_bridge.py' для обновления статистики.")
    print("=" * 60)
