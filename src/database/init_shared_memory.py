
import sqlite3
import os

DB_PATH = "data/vallround_shared_memory.sqlite"

def init_db():
    os.makedirs("data", exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    
    # 1. Очередь файлов (чтобы не захлебнуться)
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS file_queue (
        gdrive_id TEXT PRIMARY KEY,
        file_name TEXT,
        status TEXT DEFAULT 'PENDING', -- PENDING, DOWNLOADING, PARSING, COMPLETED, FAILED
        retry_count INTEGER DEFAULT 0,
        added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    ''')
    
    # 2. Граф KKS (Узлы)
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS kks_nodes (
        code TEXT PRIMARY KEY,
        description TEXT,
        source_doc TEXT,
        verified_by_jules INTEGER DEFAULT 0
    )
    ''')
    
    # 3. Связи KKS (Ребра)
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS kks_edges (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        source_kks TEXT,
        target_kks TEXT,
        relation_type TEXT,
        source_doc TEXT
    )
    ''')
    
    # 4. Мониторинг Квот (3 аккаунта)
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS api_quotas (
        account_name TEXT PRIMARY KEY,
        api_key TEXT,
        daily_limit INTEGER,
        used_today INTEGER DEFAULT 0,
        last_reset DATE DEFAULT CURRENT_DATE
    )
    ''')
    
    conn.commit()
    conn.close()
    print(f"✅ База данных инициализирована: {DB_PATH}")

if __name__ == "__main__":
    init_db()
