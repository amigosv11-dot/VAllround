import json
import os
from datetime import datetime, timezone

CONFIG_DIR = os.path.join(os.path.dirname(__file__), "config")
QUOTA_FILE = os.path.join(CONFIG_DIR, "quota_state.json")

# Искусственные лимиты (запросов в день) для контроля бюджета на платных аккаунтах.
# Бюджет $300 на 40 дней = ~$7.5 в день.
# Стоимость токенов (млн, вход): Flash = $0.075, Sonnet = $3.00, Pro = $3.50.
# 1 страница скана ≈ 5000 токенов (0.005 млн).
# Расчет:
#   Flash: 20000 запросов * 0.005M * $0.075 = $7.5 (полный бюджет только на Flash - это 20k файлов).
#   Но часть мы отдаем Sonnet и Pro.
# Компромиссное распределение лимитов:
LIMITS = {
    "flash1": {"rpd": 5000},  # ~ $1.87/day
    "flash2": {"rpd": 5000},  # ~ $1.87/day
    "sonnet2":{"rpd": 200},   # ~ $3.00/day (Сложные сканы)
    "pro1":   {"rpd": 100},   # ~ $1.75/day (Для сложных логических сверок)
    "pro2":   {"rpd": 100},   # ~ $1.75/day
    "opus2":  {"rpd": 10}     # Только экстренные вызовы (~ $0.75/day)
}

class QuotaManager:
    """
    Управляет квотами моделей. Сброс лимитов происходит по времени UTC 00:00.
    """
    def __init__(self):
        os.makedirs(CONFIG_DIR, exist_ok=True)
        self.state = self._load_state()
        self._check_reset()

    def _get_current_utc_date(self) -> str:
        """Возвращает текущую дату по UTC (сброс квот при смене даты)"""
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    def _default_state(self) -> dict:
        return {
            "date": self._get_current_utc_date(),
            "usage": {model: {"rpd": 0, "tokens": 0} for model in LIMITS.keys()}
        }

    def _load_state(self) -> dict:
        if not os.path.exists(QUOTA_FILE):
            return self._default_state()
        try:
            with open(QUOTA_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            return self._default_state()

    def _save_state(self):
        with open(QUOTA_FILE, 'w', encoding='utf-8') as f:
            json.dump(self.state, f, indent=4)

    def _check_reset(self):
        """Проверяет, нужно ли обнулить счетчик (наступил новый день по UTC)"""
        current_date = self._get_current_utc_date()
        if self.state.get("date") != current_date:
            self.state = self._default_state()
            self._save_state()

    def get_available_models(self, model_prefix: str = None) -> list:
        """
        Возвращает список доступных аккаунтов. 
        Например, model_prefix="flash" вернет ["flash1", "flash2"], если у них есть квота.
        """
        self._check_reset()
        available = []
        for model, limit in LIMITS.items():
            if model_prefix and not model.startswith(model_prefix):
                continue
            used = self.state["usage"].get(model, {"rpd": 0}).get("rpd", 0)
            if used < limit["rpd"]:
                available.append(model)
        return available

    def can_process(self, model: str) -> bool:
        """Проверка, есть ли квота у конкретного аккаунта"""
        self._check_reset()
        if model not in LIMITS:
            return False
        used = self.state["usage"].get(model, {"rpd": 0}).get("rpd", 0)
        return used < LIMITS[model]["rpd"]

    def consume(self, model: str, tokens: int = 0) -> bool:
        """Записывает использование 1 RPD для конкретной модели/аккаунта"""
        self._check_reset()
        if not self.can_process(model):
            return False
        
        if model not in self.state["usage"]:
            self.state["usage"][model] = {"rpd": 0, "tokens": 0}
            
        self.state["usage"][model]["rpd"] += 1
        self.state["usage"][model]["tokens"] += tokens
        self._save_state()
        return True
        
    def get_stats(self) -> dict:
        """Возвращает статистику для мониторинга"""
        self._check_reset()
        stats = {}
        for model in LIMITS:
            used_rpd = self.state["usage"].get(model, {}).get("rpd", 0)
            stats[model] = {
                "used_rpd": used_rpd,
                "limit_rpd": LIMITS[model]["rpd"],
                "remaining_rpd": LIMITS[model]["rpd"] - used_rpd,
                "used_tokens": self.state["usage"].get(model, {}).get("tokens", 0)
            }
        return {"date_utc": self.state["date"], "models": stats}

if __name__ == "__main__":
    import sys
    qm = QuotaManager()
    
    # Простой CLI для удобства тестирования из терминала
    if len(sys.argv) > 1:
        cmd = sys.argv[1].lower()
        model = sys.argv[2] if len(sys.argv) > 2 else None
        
        if cmd == "consume" and model:
            tokens = int(sys.argv[3]) if len(sys.argv) > 3 else 0
            if qm.consume(model, tokens):
                print(f"SUCCESS: Consumed 1 RPD for '{model}' (Tokens: {tokens})")
            else:
                print(f"ERROR: Quota exceeded for '{model}'!")
        elif cmd == "check" and model:
            if qm.can_process(model):
                print(f"OK: '{model}' has available quota.")
            else:
                print(f"FAIL: '{model}' quota exhausted.")
        elif cmd == "available":
            prefix = model # может быть None
            avail = qm.get_available_models(model_prefix=prefix)
            print(f"Available models (prefix '{prefix}'): {avail}")
        elif cmd == "stats":
            print(json.dumps(qm.get_stats(), indent=2))
        else:
            print("Usage: python quota_manager.py [stats | check <model> | consume <model> [tokens] | available [prefix]]")
    else:
        print(json.dumps(qm.get_stats(), indent=2))
