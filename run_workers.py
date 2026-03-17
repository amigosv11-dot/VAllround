import os, sys, subprocess, time

VENV_PYTHONW = r"c:\Users\Владимир\Desktop\VAllround_Labs\.venv\Scripts\pythonw.exe"
HARVESTER = r"c:\Users\Владимир\Desktop\VAllround_Labs\cloud\flash_harvester.py"

def run_worker(prefix: str):
    env = os.environ.copy()
    env["HARVESTER_ACCOUNT_PREFIX"] = prefix
    try:
        subprocess.Popen([VENV_PYTHONW, HARVESTER], 
                         env=env, 
                         creationflags=0x08000000,
                         stdout=subprocess.DEVNULL, 
                         stderr=subprocess.DEVNULL)
    except: pass

if __name__ == "__main__":
    for w in ["flash1", "flash2"]:
        run_worker(w)
        time.sleep(2)
    while True: time.sleep(100)
