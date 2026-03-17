
import sqlite3
import os
from dotenv import load_dotenv

load_dotenv('cloud/.env') # Грузим ключи

DB_PATH = "data/vallround_shared_memory.sqlite"

def seed_quotas():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    
    # 1. Твой основной ключ (Team 2 - Vision)
    key_1 = os.getenv("GEMINI_API_KEY", "dummy")
    cursor.execute("INSERT OR REPLACE INTO api_quotas (account_name, api_key, daily_limit) VALUES ('TEAM_2_VISION', ?, 1500)", (key_1,))
    
    # 2. Второй ключ (Team 1 - Analytics)
    # Если в конфиге нет второго ключа, пока используем тот же, но по-хорошему их надо 3.
    key_2 = os.getenv("GEMINI_API_KEY_2", key_1) 
    cursor.execute("INSERT OR REPLACE INTO api_quotas (account_name, api_key, daily_limit) VALUES ('TEAM_1_ANALYTICS', ?, 1500)", (key_2,))
    
    # 3. Джули (Team 3 - Support / Arbitrator)
    key_jules = os.getenv("JULIE_API_KEY", key_1) # Замени, если у нее другой ключ
    cursor.execute("INSERT OR REPLACE INTO api_quotas (account_name, api_key, daily_limit) VALUES ('JULIE_ARBITRATOR', ?, 100)", (key_jules,))
    
    conn.commit()
    conn.close()
    print("✅ Квоты аккаунтов успешно настроены в базе.")

if __name__ == "__main__":
    seed_quotas()
