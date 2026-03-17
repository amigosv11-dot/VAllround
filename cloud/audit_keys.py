import os
import re

ROOT_DIR = r"C:\Users\Владимир\Desktop\VAllround_Labs"
MODELS_LIST_FILE = os.path.join(ROOT_DIR, "models_list.txt")

# Паттерны для поиска ключей
PATTERNS = {
    "Gemini": r"AIzaSy[A-Za-z0-9_-]{33}",
    "Telegram": r"[0-9]{9,10}:[A-Za-z0-9_-]{35}"
}

def scan_keys():
    found_keys = []
    for root, dirs, files in os.walk(ROOT_DIR):
        # Пропускаем виртуальное окружение и git
        if ".venv" in root or ".git" in root:
            continue
            
        for file in files:
            if file.endswith((".py", ".md", ".json", ".txt")):
                path = os.path.join(root, file)
                # Пропускаем .env файлы и сам лог моделей
                if ".env" in file or file == "models_list.txt":
                    continue
                    
                try:
                    with open(path, "r", encoding="utf-8", errors="ignore") as f:
                        content = f.read()
                        for key_type, pattern in PATTERNS.items():
                            matches = re.findall(pattern, content)
                            if matches:
                                for m in matches:
                                    # Исключаем маскированные примеры (например КЛЮЧ_ДОМАШНЕГО_ПК)
                                    if "AIzaSy" in m and len(m) > 10:
                                        found_keys.append({"file": path, "type": key_type, "key": m})
                except Exception as e:
                    pass
    return found_keys

def compare_envs():
    env_files = [
        os.path.join(ROOT_DIR, ".env"),
        os.path.join(ROOT_DIR, "cloud", ".env"),
        os.path.join(ROOT_DIR, "Orcestr", ".env")
    ]
    
    envs_content = {}
    for path in env_files:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                content = {}
                for line in f:
                    if "=" in line and not line.startswith("#"):
                        key, val = line.strip().split("=", 1)
                        content[key.strip()] = val.strip().strip('"').strip("'")
                envs_content[path] = content
    return envs_content

if __name__ == "__main__":
    print("--- SCANNING FOR HARDCODED KEYS ---")
    keys = scan_keys()
    if keys:
        for k in keys:
            print(f"FOUND: {k['type']} key in {k['file']} -> {k['key'][:10]}...")
    else:
        print("No hardcoded keys found in code/docs (excluding .env).")
        
    print("\n--- COMPARING .ENV FILES ---")
    envs = compare_envs()
    all_keys = set()
    for c in envs.values():
        all_keys.update(c.keys())
        
    for k in sorted(all_keys):
        row = [k]
        for path in [
            os.path.join(ROOT_DIR, ".env"),
            os.path.join(ROOT_DIR, "cloud", ".env"),
            os.path.join(ROOT_DIR, "Orcestr", ".env")
        ]:
            val = envs.get(path, {}).get(k, "MISSING")
            row.append(val[:15] + "..." if len(val) > 15 else val)
        print(f"{k:25} | {row[1]:20} | {row[2]:20} | {row[3]:20}")
