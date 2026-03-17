import os, sys, subprocess, time
from google.cloud import firestore
from dotenv import load_dotenv

PROJECT_ID = "vallround"
VENV_PYTHONW = r"c:\Users\Владимир\Desktop\VAllround_Labs\.venv\Scripts\pythonw.exe"
RUN_WORKERS = r"c:\Users\Владимир\Desktop\VAllround_Labs\run_workers.py"

def check_remote_control():
    try:
        db = firestore.Client(project=PROJECT_ID)
        doc_ref = db.collection("state").document("remote_control")
        doc = doc_ref.get()
        if doc.exists and doc.to_dict().get("requested_start"):
            doc_ref.update({"requested_start": False})
            # ЗАПУСК БЕЗ ОКНА (CREATE_NO_WINDOW = 0x08000000)
            subprocess.Popen([VENV_PYTHONW, RUN_WORKERS], 
                             creationflags=0x08000000, 
                             stdout=subprocess.DEVNULL, 
                             stderr=subprocess.DEVNULL)
    except: pass

if __name__ == "__main__":
    load_dotenv(r"c:\Users\Владимир\Desktop\VAllround_Labs\cloud\.env")
    while True:
        check_remote_control()
        time.sleep(30)
