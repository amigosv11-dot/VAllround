import sqlite3
import os

desktop = r"c:\Users\Владимир\Desktop"

def scanner():
    for root, dirs, files in os.walk(desktop):
        for file in files:
            if file.endswith(".db"):
                db_path = os.path.join(root, file)
                try:
                    conn = sqlite3.connect(db_path)
                    cursor = conn.cursor()
                    cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
                    tables = [t[0] for t in cursor.fetchall()]
                    
                    for t in tables:
                        if "history" in t.lower() or "document" in t.lower():
                            cursor.execute(f"SELECT COUNT(*) FROM {t};")
                            count = cursor.fetchone()[0]
                            if count > 100:
                                print(f"FOUND: {db_path} | Table: {t} | Count: {count}")
                                # Check status distribution
                                try:
                                    cursor.execute(f"SELECT status, COUNT(*) FROM {t} GROUP BY status;")
                                    stats = cursor.fetchall()
                                    print(f"  - Stats: {stats}")
                                except:
                                    pass
                    conn.close()
                except:
                    pass

if __name__ == "__main__":
    scanner()
