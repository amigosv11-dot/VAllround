import os
from pathlib import Path
from dotenv import load_dotenv

ROOT_DIR = Path(__file__).parent.parent.parent
load_dotenv(ROOT_DIR / ".env")

VPN_DEVICES = {
    "vm1":   {"ip": "10.66.66.1",  "name": "tg-bot-vm",  "role": "orchestrator", "ports": [8080, 8000]},
    "vm2":   {"ip": "10.66.66.2",  "name": "vm2",         "role": "worker",       "ports": [8080, 8081]},
    "vm3":   {"ip": "10.66.66.3",  "name": "vm3",         "role": "worker+gw",    "ports": [8080, 8081]},
    "pc":    {"ip": "10.66.66.10", "name": "pc",           "role": "dev+ocr",      "ports": []},
    "phone": {"ip": "10.66.66.20", "name": "phone",        "role": "mobile",       "ports": []},
}

ACCOUNTS = {
    "account_1": {"email": "amigosv11@gmail.com", "gcp_project": "vallround", "vm": "vm1"},
    "account_2": {"email": "vl.vl.saltykov@gmail.com", "gcp_project": "labsallround", "vm": "vm2"},
    "account_3": {"email": "tvinarena123@gmail.com", "gcp_project": "LLMpro", "vm": "vm3"},
}

API_KEYS = {
    "flash1": os.getenv("GEMINI_API_KEY"),
    "flash2": os.getenv("GEMINI_API_KEY_2"),
    "flash4": os.getenv("GEMINI_API_KEY_4"),
    "flash5": os.getenv("GEMINI_API_KEY_5"),
}

TELEGRAM = {
    "important_token": os.getenv("TELEGRAM_IMPORTANT_TOKEN"),
    "chat_id": int(os.getenv("TELEGRAM_CHAT_ID", "1478530512")),
}

HEALTH_PORT = 8080
TASK_PORT = 8081
API_PORT = 8000
