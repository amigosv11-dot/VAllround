# Инструкция для LEAD: Деплой Telegram-бота на Google Cloud VM (e2-micro)

Для 24/7 работы бота (и обхода ограничений домашних провайдеров) мы поднимем бесплатную виртуальную машину в Google Cloud. 
Так как ваш локальный терминал `gcloud` зависает при работе агента, прошу вас выполнить эти команды вручную (это займет 3-4 минуты).

## Шаг 1. Создание Виртуальной Машины
Откройте локальный терминал Windows (`cmd` или `PowerShell`) и выполните эту большую команду целиком.
Она создаст самую слабую (и полностью бесплатную в месяц) машину `e2-micro` в зоне `us-central1-f`:

```bash
gcloud compute instances create tg-bot-vm --project=vallround --zone=us-central1-f --machine-type=e2-micro --image-family=debian-12 --image-project=debian-cloud --boot-disk-size=10GB --boot-disk-type=pd-standard --scopes=https://www.googleapis.com/auth/cloud-platform
```

*(Если спросит про включение Compute Engine API — соглашайтесь `y`)*.

---

## Шаг 2. Подключение к серверу
Когда машина запустится (появится статус RUNNING), подключитесь к ней через SSH:

```bash
gcloud compute ssh tg-bot-vm --zone=us-central1-f --project=vallround
```

*(Может попросить сгенерировать SSH ключи или спросить про пароль (фразу) доступа — просто жмите Enter, оставляя пароль пустым)*.

---

## Шаг 3. Установка бота на сервере
Как только вы увидите зеленое приветствие Linux (что-то вроде `vladimir@tg-bot-vm:~$`), выполните следующие команды по очереди (можно скопировать весь блок и вставить):

```bash
# 1. Обновляем систему и ставим нужные пакеты (git, python, tmux)
sudo apt update && sudo apt install -y git python3-pip python3-venv tmux

# 2. Клонируем наш репозиторий с кодом бота из GitHub 
# ВАЖНО: У вас должен быть код на GitHub. Если его там еще нет, скажите мне, я помогу загрузить!
# Пока используем папку-заглушку и скачаем скрипт напрямую, если гита нет:
mkdir -p ~/vallround_bot/cloud/config
cd ~/vallround_bot

# 3. Создаем виртуальное окружение Python
python3 -m venv venv
source venv/bin/activate

# 4. Устанавливаем библиотеки Google Cloud и Requests
pip install google-cloud-pubsub requests

# 5. Загружаем сам скрипт бота (скачиваем его прямо с вашего локального ПК пока нельзя, 
# поэтому я подготовлю для вас команду копирования локальных файлов в следующем шаге)
```

**Действие для вас сейчас:**
Выполните **Шаг 1** и **Шаг 2** в вашем терминале. Как только вы успешно подключитесь к `tg-bot-vm` по SSH (увидите `vladimir@tg-bot-vm:~`), напишите мне: *"Я на сервере"*.

*Тогда я дам вам точную команду `gcloud compute scp`, чтобы закинуть на сервер два нужных файла (`telegram_bot.py` и `telegram_config.json`) с вашего компьютера.*
