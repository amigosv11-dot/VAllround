import os
import datetime
import subprocess
import webbrowser
import platform
import shutil
import sys

# Конфигурация
ROOT_DIR = os.path.dirname(os.path.abspath(__file__))

# Добавляем путь к боту для импорта telegram_utils
BOT_DIR = os.path.join(os.path.dirname(ROOT_DIR), "бот")
if BOT_DIR not in sys.path:
    sys.path.append(BOT_DIR)

# Пока закомментируем импорт telegram_utils, так как папки бот в новом окружении нет
# import telegram_utils

LAST_RUN_FILE = os.path.join(ROOT_DIR, "last_daily_run.txt")
BRIEFING_FILE = os.path.join(ROOT_DIR, "daily_briefing.md")
CLEANUP_SCRIPT = os.path.join(ROOT_DIR, "cleaning_agent.py")
BACKUPS_DIR = os.path.join(ROOT_DIR, "backups")

def is_first_run_today():
    today = datetime.date.today().isoformat()
    if os.path.exists(LAST_RUN_FILE):
        with open(LAST_RUN_FILE, "r") as f:
            last_run = f.read().strip()
        if last_run == today:
            return False
    
    # Обновляем дату запуска
    with open(LAST_RUN_FILE, "w") as f:
        f.write(today)
    return True

def create_backup():
    print("Создание резервной копии...")
    if not os.path.exists(BACKUPS_DIR):
        os.makedirs(BACKUPS_DIR)
        
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d_%H%M")
    backup_name = f"backup_{timestamp}"
    target_dir = os.path.join(BACKUPS_DIR, backup_name)
    
    try:
        # Игнорируем тяжелые папки и сам каталог бэкапов
        shutil.copytree(ROOT_DIR, target_dir, ignore=shutil.ignore_patterns('02_WD', 'backups', '__pycache__', '.git', '*.pyc', '*.tmp', '.vscode'))
        return f"Резервная копия успешно создана: {backup_name}"
    except Exception as e:
        return f"Ошибка при создании бэкапа: {e}"

def run_cleanup():
    print("Запуск очистки системы...")
    try:
        # Запускать ли очистку? Пока закомментируем, чтобы не крашился в пустой среде
        # subprocess.run(["python", CLEANUP_SCRIPT], check=True)
        return "В VAllround_Labs пока нет скрипта очистки. Пропущено."
    except Exception as e:
        return f"Ошибка при запуске очистки: {e}"

def create_briefing(backup_text, cleanup_text):
    today = datetime.date.today().strftime("%Y-%m-%d")
    content = f"""# 🌤️ Ежедневная Сводка - {today}

## 💾 Бэкап
```text
{backup_text}
```

## 🧹 Результаты Очистки
```text
{cleanup_text}
```

---
*Сводка сгенерирована автоматически при старте.*
"""
    with open(BRIEFING_FILE, "w", encoding="utf-8") as f:
        f.write(content)
    return BRIEFING_FILE

def open_file(filepath):
    if platform.system() == 'Windows':
        os.startfile(filepath)
    else:
        # Fallback for others, though user is typicaly Windows here
        webbrowser.open(filepath)

def main():
    print("Проверка первого запуска за сегодня...")
    if not is_first_run_today():
        print("Сегодня скрипт уже запускался. Пропускаем.")
        # Можно все равно открыть брифинг, если он есть?
        if os.path.exists(BRIEFING_FILE):
             open_file(BRIEFING_FILE)
        return

    print("Первый запуск! Выполняю задачи...")
    
    # 1. Бэкап (ДО очистки)
    backup_res = create_backup()

    # 2. Очистка
    cleanup_res = run_cleanup()
    
    # 3. Создание брифинга
    briefing_path = create_briefing(backup_res, cleanup_res)
    
    # 4. Открытие брифинга
    print(f"Открываю сводку: {briefing_path}")
    open_file(briefing_path)

    # 4.1. Компиляция файлов памяти (ТИХО)
    print("Сборка текущего контекста памяти...")
    try:
        pythonw_path = r"C:\Users\Владимир\AppData\Local\Programs\Python\Python311\pythonw.exe"
        CREATE_NO_WINDOW = 0x08000000
        subprocess.run([pythonw_path, os.path.join(ROOT_DIR, "memory_compiler.py")], 
                       check=True, creationflags=CREATE_NO_WINDOW)
    except Exception as e:
        print(f"Ошибка компиляции памяти: {e}")

    # 5. Отправка уведомления в Telegram
    print("Отправка отчета в Telegram...")
    try:
        summary_message = f"☀️ Ежедневный запуск - {datetime.date.today()}\n\n💾 {backup_res}\n\n🧹 Очистка:\n{cleanup_res[:100]}..."
        # telegram_utils.send_message(summary_message)
        print(f"Симуляция Telegram (бот не установлен): \n{summary_message}")
    except Exception as e:
        print(f"Ошибка отправки Telegram: {e}")

if __name__ == "__main__":
    main()
