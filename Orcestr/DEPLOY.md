# Деплой Оркестратора v3 на ВМ (tg-bot-vm)

## Шаг 1. Копирование файлов на ВМ

Выполни эти команды в **локальном PowerShell** (не в SSH):

```bash
# Основной оркестратор v3
gcloud compute scp "C:\Users\Владимир\Desktop\VAllround_Labs\cloud\orchestrator.py" amigosv11@tg-bot-vm:~/orchestrator.py --zone=us-central1-f --project=vallround

# Менеджер квот (нужен orchestrator'у)
gcloud compute scp "C:\Users\Владимир\Desktop\VAllround_Labs\Orcestr\quota_manager.py" amigosv11@tg-bot-vm:~/quota_manager.py --zone=us-central1-f --project=vallround

# Systemd сервис
gcloud compute scp "C:\Users\Владимир\Desktop\VAllround_Labs\Orcestr\orchestrator.service" amigosv11@tg-bot-vm:~/orchestrator.service --zone=us-central1-f --project=vallround

# .env с 3 токенами и KEY_3
gcloud compute scp "C:\Users\Владимир\Desktop\VAllround_Labs\cloud\.env" amigosv11@tg-bot-vm:~/.env --zone=us-central1-f --project=vallround

# Конфиг с 3 ботами
gcloud compute scp "C:\Users\Владимир\Desktop\VAllround_Labs\cloud\config\telegram_config.json" amigosv11@tg-bot-vm:~/config/telegram_config.json --zone=us-central1-f --project=vallround
```

## Шаг 2. Подключение по SSH

```bash
gcloud compute ssh tg-bot-vm --zone=us-central1-f --project=vallround
```

## Шаг 3. Установка зависимостей (на ВМ)

```bash
sudo apt update && sudo apt install -y python3-pip python3-venv

# Создаём venv (если ещё нет)
python3 -m venv ~/venv
source ~/venv/bin/activate

# Ставим библиотеки (v3: + requests)
pip install python-telegram-bot python-dotenv google-cloud-firestore google-cloud-pubsub google-genai firebase-admin requests
```

## Шаг 4. Подготовка конфигов (на ВМ)

```bash
# Создаём директорию для конфига
mkdir -p ~/config

# Если telegram_config.json не был скопирован в ~/config/, скопируем из ~
# cp ~/telegram_config.json ~/config/telegram_config.json
```

## Шаг 5. Тест запуска (на ВМ)

```bash
source ~/venv/bin/activate
python3 ~/orchestrator.py
```

```markdown
Если бот ответит в Telegram «✅ VAllround Orchestrator v3 запущен!» — всё ок.
Проверки:
  /ping → должен ответить «🏓 Понг (v3)!» с информацией о KEY_3 и Important
  Напиши текст → Gemini Flash должен ответить (через KEY_3)
  📊 Квоты → показать квоты (нужен Firestore)
Если бот не запускается — проверь .env.
Останови его: Ctrl+C.
```

## Шаг 6. Установка systemd-сервиса (на ВМ)

```bash
# Обновляем путь к venv в сервисе
sudo cp ~/orchestrator.service /etc/systemd/system/orchestrator.service

# ВАЖНО: отредактируй ExecStart на путь к venv python:
sudo sed -i 's|/usr/bin/python3|/home/amigosv11/venv/bin/python3|' /etc/systemd/system/orchestrator.service

# Включаем и запускаем
sudo systemctl daemon-reload
sudo systemctl enable orchestrator
sudo systemctl start orchestrator

# Проверка статуса
sudo systemctl status orchestrator
```

## Шаг 7. Проверка логов

```bash
journalctl -u orchestrator -f
```

## Управление после установки

```bash
sudo systemctl restart orchestrator   # перезапуск
sudo systemctl stop orchestrator      # остановка
sudo systemctl status orchestrator    # статус
journalctl -u orchestrator --since "5 min ago"  # логи за 5 мин
```

## Ключевые переменные v3

| Переменная | Описание |
|---|---|
| `TELEGRAM_LABS_TOKEN` | Labs бот (865) — основной polling |
| `TELEGRAM_IMPORTANT_TOKEN` | Important бот (875) — HTTP алерты квот |
| `TELEGRAM_ALLROUND_TOKEN` | Allround бот (796) — общий |
| `GEMINI_API_KEY_3` | 3-й ключ — основной для Orchestrator на VM |
| `PROJECT_ID` | `vallround` |

## Изменения v3 vs v2

- **3 Telegram-бота** вместо 1 (Labs, Important, Allround)
- **Important алерты** через HTTP API (со звуком) вместо того же polling-бота
- **GEMINI_API_KEY_3** используется по умолчанию (не квота-зависимый выбор)
- **QUOTA_ALERT_PERCENT = 30%** вместо фиксированного порога в RPD
- Обратная совместимость: `TELEGRAM_MANAGER_TOKEN` → фолбэк на `TELEGRAM_LABS_TOKEN`
