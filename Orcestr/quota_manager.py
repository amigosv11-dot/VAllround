import json
import os
import socket
from datetime import datetime, timezone, timedelta

try:
    import firebase_admin
    from firebase_admin import credentials, firestore
    try:
        from google.api_core.datetime_helpers import DatetimeWithNanoseconds
    except ImportError:
        pass
    HAS_FIRESTORE = True
except ImportError:
    HAS_FIRESTORE = False
    print("[QuotaManager] Firestore not available. Running in local-only mode.")

CONFIG_DIR = os.path.join(os.path.dirname(__file__), "config")
QUOTA_FILE = os.path.join(CONFIG_DIR, "quota_state_v2.json")

# Ключи и их описания
API_KEYS = {
    "key1_laptop": "Ключ 1 (Ноутбук)",
    "key2_pc":     "Ключ 2 (ПК)",
    "key3_res":    "Ключ 3 (Резерв)"
}

# Лимиты для моделей на КАЖДОМ из ключей
MODEL_LIMITS = {
    "flash":  {"type": "daily", "limit": 1500},
    "pro":    {"type": "daily", "limit": 50},
    "sonnet": {"type": "rolling", "hours": 5, "limit": 50},
    "opus":   {"type": "rolling", "hours": 5, "limit": 50}
}

class QuotaManager:
    """
    Управляет квотами:
    - Дневные счетчики пишутся в `daily_quotas/{date}`
    - Все логи пишутся в `api_calls` (для 5-часовых плавающих окон)
    """
    def __init__(self):
        os.makedirs(CONFIG_DIR, exist_ok=True)
        self.computer_name = os.getenv("COMPUTERNAME", socket.gethostname())
        self.db = None
        
        if HAS_FIRESTORE:
            try:
                if not firebase_admin._apps:
                    if os.getenv("GOOGLE_APPLICATION_CREDENTIALS"):
                        cred = credentials.ApplicationDefault()
                        firebase_admin.initialize_app(cred)
                    else:
                        firebase_admin.initialize_app()
                
                project_id = os.getenv("PROJECT_ID", "vallround")
                self.db = firestore.Client(project=project_id)
            except Exception as e:
                print(f"[QuotaManager] Ошибка Firestore: {e}")
                
        self.local_state = self._load_local_state()
        self._check_reset_local()

    def _get_current_utc_date(self) -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    def _default_state(self) -> dict:
        usage = {}
        for key in API_KEYS:
            usage[key] = {}
            for model in MODEL_LIMITS:
                usage[key][model] = {"rpd": 0, "tokens": 0}
        return {"date": self._get_current_utc_date(), "usage": usage}

    # ================= ЛОКАЛЬНЫЙ FALLBACK =================
    def _load_local_state(self) -> dict:
        if not os.path.exists(QUOTA_FILE):
            return self._default_state()
        try:
            with open(QUOTA_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            return self._default_state()

    def _save_local_state(self):
        with open(QUOTA_FILE, 'w', encoding='utf-8') as f:
            json.dump(self.local_state, f, indent=4)

    def _check_reset_local(self):
        current_date = self._get_current_utc_date()
        if self.local_state.get("date") != current_date:
            self.local_state = self._default_state()
            self._save_local_state()

    # ================= CLOUD DATA FETCHING =================
    def _get_cloud_daily_state(self) -> dict:
        if not self.db:
            return self.local_state
            
        current_date = self._get_current_utc_date()
        doc_ref = self.db.collection("daily_quotas").document(current_date)
        doc = doc_ref.get()
        
        if doc.exists:
            data = doc.to_dict()
            if "usage" not in data:
                data["usage"] = self._default_state()["usage"]
            else:
                # Обогащаем ключи, если их нет (защита от KeyError)
                for key in API_KEYS:
                    if key not in data["usage"]: data["usage"][key] = {}
                    for model in MODEL_LIMITS:
                        if model not in data["usage"][key]:
                            data["usage"][key][model] = {"rpd": 0, "tokens": 0}
            return data
        else:
            new_state = self._default_state()
            doc_ref.set(new_state)
            return new_state

    def _get_rolling_usage(self, key_id: str, model: str) -> int:
        """Считает количество запросов в плавающем окне (например, за последние 5 часов)."""
        if not self.db:
            # Для локального тестирования откатываемся на суточную квоту
            return self.local_state["usage"][key_id][model]["rpd"]
            
        hours = MODEL_LIMITS[model]["hours"]
        cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
        
        # Получаем количество вызовов (без агрегации пока, чтобы точно работало в любых версиях)
        calls_ref = self.db.collection("api_calls")
        query = calls_ref.where("api_key_used", "==", key_id)\
                         .where("model", "==", model)\
                         .where("timestamp", ">=", cutoff)
        
        try:
            # list() вытягивает доки, len() считает.
            results = list(query.stream())
            return len(results)
        except Exception as e:
            print(f"[QuotaManager] Aggregate query error: {e}")
            return 0

    def get_remaining(self, key_id: str, model: str) -> int:
        """Возвращает остаток квоты (с учетом типа квоты - daily или rolling)"""
        limit_data = MODEL_LIMITS[model]
        limit = limit_data["limit"]
        
        if limit_data["type"] == "daily":
            state = self._get_cloud_daily_state()
            used = state["usage"].get(key_id, {}).get(model, {}).get("rpd", 0)
            return max(0, limit - used)
        else:
            # Rolling (5-hour window)
            used = self._get_rolling_usage(key_id, model)
            return max(0, limit - used)

    # ================= SMART FALLBACK =================
    def get_best_key(self, model: str, preferred_key: str = None) -> (str, int):
        """
        Возвращает (key_id, remaining_quota).
        Логика: берет preferred_key, если остаток > 30%. 
        Иначе берет key3_res (если у него остаток > 30% или больше чем у preferred).
        """
        if preferred_key not in API_KEYS:
            preferred_key = "key1_laptop"  # fallback default
            
        limit = MODEL_LIMITS[model]["limit"]
        threshold = limit * 0.30
        
        pref_rem = self.get_remaining(preferred_key, model)
        
        if pref_rem >= threshold:
            return preferred_key, pref_rem
            
        # USER REQUEST: Exclude flash from fallback to key3_res
        if model == "flash":
            print(f"[QuotaManager] Фолбэк на key3_res ЗАПРЕЩЕН для модели 'flash'. Возвращаем {preferred_key} ({pref_rem})")
            return preferred_key, pref_rem
            
        # fallback to res
        res_key = "key3_res"
        res_rem = self.get_remaining(res_key, model)
        
        if res_rem >= threshold or res_rem > pref_rem:
            print(f"[QuotaManager] Фолбэк на {res_key} для {model} (осталось {res_rem} против {pref_rem} на {preferred_key})")
            return res_key, res_rem
            
        # If both are very low, return the one with slightly more
        if pref_rem >= res_rem:
            return preferred_key, pref_rem
        else:
            return res_key, res_rem

    # ================= CONSUMPTION =================
    def consume(self, key_id: str, model: str, tokens: int = 0, script_name: str = "unknown") -> bool:
        """Списывает 1 запрос с указанной модели на указанном ключе."""
        if key_id not in API_KEYS or model not in MODEL_LIMITS:
            return False
            
        rem = self.get_remaining(key_id, model)
        if rem <= 0:
            return False
            
        current_date = self._get_current_utc_date()
        timestamp = datetime.now(timezone.utc)
        
        if self.db:
            try:
                # 1. Запись в универсальный лог (для rolling таймингов и аналитики)
                log_ref = self.db.collection("api_calls").document()
                log_ref.set({
                    "timestamp": timestamp,
                    "api_key_used": key_id,
                    "model": model,
                    "tokens": tokens,
                    "device_name": self.computer_name,
                    "script_name": script_name
                })
                
                # 2. Обновление дневного счетчика (для daily лимитов и токенов)
                doc_ref = self.db.collection("daily_quotas").document(current_date)
                doc_ref.set({
                    "usage": {
                        key_id: {
                            model: {
                                "rpd": firestore.Increment(1),
                                "tokens": firestore.Increment(tokens)
                            }
                        }
                    }
                }, merge=True)
            except Exception as e:
                print(f"[QuotaManager] Ошибка облака: {e}")
                
        # Local state fallback update
        self._check_reset_local()
        base = self.local_state["usage"].setdefault(key_id, {}).setdefault(model, {"rpd": 0, "tokens": 0})
        base["rpd"] += 1
        base["tokens"] += tokens
        self._save_local_state()
        
        return True
        
    def get_stats(self) -> dict:
        """Полный отчет по всем ключам и моделям."""
        state = self._get_cloud_daily_state()
        stats = {}
        
        for key_id, key_desc in API_KEYS.items():
            stats[key_id] = {"name": key_desc, "models": {}}
            for model, limit_data in MODEL_LIMITS.items():
                limit = limit_data["limit"]
                if limit_data["type"] == "daily":
                    used_rpd = state["usage"].get(key_id, {}).get(model, {}).get("rpd", 0)
                    used_tokens = state["usage"].get(key_id, {}).get(model, {}).get("tokens", 0)
                    rem = max(0, limit - used_rpd)
                    stats[key_id]["models"][model] = {
                        "type": "daily", "limit": limit, "used": used_rpd, "rem": rem, "tokens": used_tokens
                    }
                else: # rolling
                    used_rpd = self._get_rolling_usage(key_id, model)
                    used_tokens = state["usage"].get(key_id, {}).get(model, {}).get("tokens", 0) # tokens are just daily sum for analytics
                    rem = max(0, limit - used_rpd)
                    stats[key_id]["models"][model] = {
                        "type": f"rolling_{limit_data['hours']}h", "limit": limit, "used": used_rpd, "rem": rem, "tokens": used_tokens
                    }
        return {"date_utc": state.get("date", self._get_current_utc_date()), "keys": stats}

if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv()
    
    import sys
    qm = QuotaManager()
    
    # Simple CLI 
    if len(sys.argv) > 1:
        cmd = sys.argv[1].lower()
        
        if cmd == "test_best":
            model = sys.argv[2] if len(sys.argv) > 2 else "pro"
            pref = sys.argv[3] if len(sys.argv) > 3 else "key1_laptop"
            best, rem = qm.get_best_key(model, pref)
            print(f"Для модели '{model}' (предпочитаем {pref}) выбран ключ: {best} (остаток: {rem})")
            
        elif cmd == "consume":
            key = sys.argv[2]
            model = sys.argv[3]
            tokens = int(sys.argv[4]) if len(sys.argv) > 4 else 0
            if qm.consume(key, model, tokens, "cli_test"):
                print(f"SUCCESS: Consumed on '{key} / {model}' (Tokens: {tokens})")
            else:
                print(f"ERROR: Quota exceeded for '{key} / {model}'!")
                
        elif cmd == "stats":
            print(json.dumps(qm.get_stats(), indent=2, ensure_ascii=False))
        else:
            print("Usage: python quota_manager.py [stats | test_best <model> [pref_key] | consume <key> <model> [tokens]]")
    else:
        print(json.dumps(qm.get_stats(), indent=2, ensure_ascii=False))
