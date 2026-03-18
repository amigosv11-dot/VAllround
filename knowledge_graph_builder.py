import os
import re
import json
import time
import sqlite3
import threading
import requests
import concurrent.futures
from pathlib import Path
from itertools import cycle
from pydantic import BaseModel, Field, validator
import google.generativeai as genai
from dotenv import load_dotenv

# --- CONFIGURATION (CONFIGURATION) ---
load_dotenv()

# Key rotation mapping (from Limit Recon)
def get_all_keys():
    keys = []
    env_path = os.path.join(os.getcwd(), ".env")
    if os.path.exists(env_path):
        with open(env_path, "r", encoding="utf-8") as f:
            for line in f:
                if "=" in line and ("GEMINI_API_KEY" in line or "Gemini API Key" in line):
                    try: 
                        k = line.split("=")[1].strip().strip('"').strip("'")
                        if k and k not in keys: keys.append(k)
                    except: pass
    return keys

API_KEYS = get_all_keys()
keys_cycle = cycle(API_KEYS)

# Models from model list recon
MODEL_PRO = "models/gemini-3.1-pro-preview"
MODEL_FLASH = "models/gemini-3.1-flash-lite-preview"

# Path settings
DB_PATH = r"c:\Users\Владимир\Desktop\VAllround_Labs\parsing_v6.db"
OUTPUT_DIR = Path(r"c:\Users\Владимир\Desktop\VAllround_Labs\KnowledgeGraph_Output")
MAX_THREADS = 4

# --- DATA MODELS (PYDANTIC) ---
class GraphNode(BaseModel):
    id: str
    type: str # Equipment, System, Document, Terminal, Pin
    description: str = ""
    properties: dict = {}

class GraphEdge(BaseModel):
    source: str
    target: str
    relation: str # CONNECTED_TO, PART_OF, SIGNAL_FLOW
    value: str = ""

class DocumentAnalysis(BaseModel):
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    kks_found: list[str]

# --- CORE LOGIC ---
def get_client():
    key = next(keys_cycle)
    genai.configure(api_key=key)
    return genai

def process_document(file_path):
    client = get_client()
    model = genai.GenerativeModel(MODEL_PRO)
    
    prompt = """
    Ты - эксперт по документации АЭС (KKS/Engineering). 
    1. Найди все KKS коды (например, 10UJA, 10CYA).
    2. Извлеки узлы (Node) и связи (Edge) для графа соединений.
    3. Если это электрический эскиз - найди клеммы и распиновку.
    
    Верни ТОЛЬКО JSON:
    {
      "nodes": [{"id": "KKS", "type": "Equipment/Signal", "description": ".."}],
      "edges": [{"source": "A", "target": "B", "relation": "CONNECTED_TO"}],
      "kks_found": [".."]
    }
    """
    
    try:
        # Upload using File API
        raw_file = genai.upload_file(file_path)
        while raw_file.state.name == "PROCESSING": time.sleep(2); raw_file = genai.get_file(raw_file.name)
        
        response = model.generate_content([raw_file, prompt], 
                                          generation_config={"response_mime_type": "application/json"})
        
        result = json.loads(response.text)
        # Validation
        validated = DocumentAnalysis(**result)
        return validated
    except Exception as e:
        print(f"[!] Error {os.path.basename(file_path)}: {e}")
        return None

def main():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    # Start scanning batch_1
    root_job = Path(r"c:\Users\Владимир\Desktop\VAllround_Labs\data_batches\batch_1")
    files = list(root_job.rglob("*.pdf"))
    
    print(f"[*] Starting Graph Mission on {len(files)} files.")
    
    for f in files:
        print(f"[*] Processing: {f.name}")
        analysis = process_document(str(f))
        if analysis:
            out_file = OUTPUT_DIR / f"{f.stem}_graph.json"
            with open(out_file, "w", encoding="utf-8") as out:
                out.write(analysis.json(indent=2, ensure_ascii=False))
            print(f"[+] Saved Graph: {out_file.name}")

if __name__ == "__main__":
    main()
