import json
import os
from datetime import datetime
from google.cloud import firestore

# Константы
PROJECT_ID = "vallround"
GLOBAL_BUDGET_LIMIT_USD = 10.00  # Увеличили лимит до $10/день для обмена
CRITICAL_THRESHOLD = 0.90       # 90% лимита для алертов
SHARED_KEY_ID = "flash3"        # Ключ Julie (AI Pro) — донор для обмена

# Реальные цены Vertex AI / Gemini API (на 2026)
# Усредненные цены: Flash $0.15/1M, Pro $2.50/1M
PRICES = {
    "flash": 0.15 / 1_000_000, 
    "pro": 2.50 / 1_000_000
}

# Лимиты по ключам (ИНДИВИДУАЛЬНЫЕ БЮДЖЕТЫ В $)
LIMITS = {
    "flash1": {"rpd": 10000, "price_group": "flash", "budget_usd": 3.00, "is_free": True},
    "flash2": {"rpd": 10000, "price_group": "flash", "budget_usd": 3.00, "is_free": True},
    "flash3": {"rpd": 300,   "price_group": "flash", "budget_usd": 5.00, "is_free": False, "role": "donor"},
    "flash4": {"rpd": 10000, "price_group": "flash", "budget_usd": 2.00, "is_free": True},
    "flash5": {"rpd": 10000, "price_group": "flash", "budget_usd": 2.00, "is_free": True},
    "flash6": {"rpd": 10000, "price_group": "flash", "budget_usd": 2.00, "is_free": True},
    "flash7": {"rpd": 10000, "price_group": "flash", "budget_usd": 2.00, "is_free": True},
    "flash8": {"rpd": 10000, "price_group": "flash", "budget_usd": 2.00, "is_free": True},
    "flash9": {"rpd": 10000, "price_group": "flash", "budget_usd": 2.00, "is_free": True},
    "pro1":   {"rpd": 1000,  "price_group": "pro",   "budget_usd": 5.00, "is_free": False}
}

class QuotaManager:
    def __init__(self):
        self.db = firestore.Client(project=PROJECT_ID)
        self.doc_ref = self.db.collection("state").document("quotas")
        self._check_reset()

    def _get_current_date(self) -> str:
        return datetime.now().date().strftime("%Y-%m-%d")

    def _check_reset(self):
        doc = self.doc_ref.get()
        current_date = self._get_current_date()
        
        if not doc.exists or doc.to_dict().get("date") != current_date:
            old_locked = doc.to_dict().get("system_locked", False) if doc.exists else False
            
            # Инициализация новой записи дня
            self.doc_ref.set({
                "date": current_date,
                "total_spent": 0.0,
                "system_locked": old_locked,
                "exchange_pool": 0, # Зарезервировано для обмена (в запросах)
                "usage": {m: {"rpd": 0, "tokens": 0, "spent": 0.0} for m in LIMITS}
            }, merge=True)

    def get_stats(self) -> dict:
        self._check_reset()
        data = self.doc_ref.get().to_dict()
        models_stats = {}
        for m in LIMITS:
            u = data["usage"].get(m, {"rpd":0, "tokens":0, "spent": 0.0})
            models_stats[m] = {
                "used_rpd": u["rpd"],
                "limit_rpd": LIMITS[m]["rpd"],
                "remaining_rpd": max(0, LIMITS[m]["rpd"] - u["rpd"]),
                "used_tokens": u["tokens"],
                "spent_usd": u.get("spent", 0.0),
                "budget_usd": LIMITS[m]["budget_usd"],
                "is_free": LIMITS[m].get("is_free", True)
            }
        return {
            "date": data["date"],
            "total_spent_usd": data.get("total_spent", 0.0),
            "budget_limit_usd": GLOBAL_BUDGET_LIMIT_USD,
            "system_locked": data.get("system_locked", False),
            "exchange_pool": data.get("exchange_pool", 0),
            "models": models_stats
        }

    def can_process(self, key_id: str) -> bool:
        self._check_reset()
        doc = self.doc_ref.get()
        if not doc.exists: return False
        data = doc.to_dict()
        
        # 1. Глобальный замок
        if data.get("system_locked", False):
            print(f"🛑 SYSTEM LOCKED.")
            return False
            
        # 2. Глобальный бюджет
        current_total = data.get("total_spent", 0.0)
        if current_total >= GLOBAL_BUDGET_LIMIT_USD:
            self._lock_system(f"Global budget exceeded: ${current_total}")
            return False
            
        # 3. Проверка ключа
        if key_id not in LIMITS: return False
        
        key_usage = data["usage"].get(key_id, {"spent": 0.0, "rpd": 0})
        
        # 4. Индивидуальный бюджет ключа
        if key_usage.get("spent", 0.0) >= LIMITS[key_id]["budget_usd"]:
            print(f"⚠️ Key {key_id} budget reached: ${key_usage['spent']}")
            return False

        return key_usage["rpd"] < LIMITS[key_id]["rpd"]

    def _lock_system(self, reason: str):
        self.doc_ref.update({"system_locked": True})
        print(f"🚨🚨🚨 LOCK: {reason}")
        
    def consume(self, key_id: str, tokens: int = 0) -> bool:
        if key_id not in LIMITS: return False
        
        price_group = LIMITS[key_id]["price_group"]
        cost = tokens * PRICES.get(price_group, 0)
        
        self.doc_ref.update({
            f"usage.{key_id}.rpd": firestore.Increment(1),
            f"usage.{key_id}.tokens": firestore.Increment(tokens),
            f"usage.{key_id}.spent": firestore.Increment(cost),
            "total_spent": firestore.Increment(cost)
        })
        
        # Проверка лимитов после списания
        data = self.doc_ref.get().to_dict()
        if data.get("total_spent", 0.0) >= GLOBAL_BUDGET_LIMIT_USD:
            self._lock_system("Daily limit reached.")
            
        return True
