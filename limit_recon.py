import os
import time
import requests
import google.generativeai as genai
from dotenv import load_dotenv

# Загружаем переменные
load_dotenv()

def get_all_keys():
    """Извлекает все ключи Gemini из .env вручную, так как dotenv может перезаписывать одинаковые имена"""
    keys = []
    # Читаем файл напрямую для поиска всех вхождений
    env_path = os.path.join(os.getcwd(), ".env")
    if os.path.exists(env_path):
        with open(env_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"): continue
                if "GEMINI_API_KEY" in line or "Gemini API Key" in line:
                    try:
                        key = line.split("=")[1].strip().strip('"').strip("'")
                        if key and key not in keys:
                            keys.append(key)
                    except: pass
    return keys

def send_tg(text):
    token = os.getenv("TELEGRAM_MANAGER_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat_id: return
    try:
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        payload = {"chat_id": chat_id, "text": f"🔧 <b>Limit Reconnaissance:</b>\n{text}", "parse_mode": "HTML"}
        requests.post(url, json=payload, timeout=10)
    except: pass

def check_key(key):
    try:
        genai.configure(api_key=key)
        model = genai.GenerativeModel('models/gemini-3-flash-preview')
        start = time.time()
        response = model.generate_content("ping", generation_config={"max_output_tokens": 5})
        latency = (time.time() - start) * 1000
        if response.text:
            return True, latency
    except Exception as e:
        return False, str(e)
    return False, "Unknown error"

def main():
    keys = get_all_keys()
    print(f"[*] Найдено {len(keys)} уникальных ключей.")
    
    report = []
    active_count = 0
    
    for i, key in enumerate(keys, 1):
        status, result = check_key(key)
        mask = key[:8] + "..." + key[-4:]
        if status:
            active_count += 1
            report.append(f"✅ {i}. {mask} | Latency: {result:.0f}ms")
            print(f"  [V] Key {i} OK")
        else:
            report.append(f"❌ {i}. {mask} | Error: {result}")
            print(f"  [X] Key {i} Failed: {result}")
            
    final_msg = "\n".join(report)
    summary = f"\n\n<b>Итог:</b> Активно {active_count}/{len(keys)} ключей."
    send_tg(final_msg + summary)
    print("\n" + final_msg + summary)

if __name__ == "__main__":
    main()
