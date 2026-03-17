"""Установка зависимостей и запуск drive_index.py --build."""
import subprocess
import sys

def main():
    subprocess.run([sys.executable, "-m", "pip", "install",
                    "google-auth", "google-auth-oauthlib", "google-api-python-client"],
                   check=True)
    subprocess.run([sys.executable, "drive_index.py", "--build"], check=True)

if __name__ == "__main__":
    main()