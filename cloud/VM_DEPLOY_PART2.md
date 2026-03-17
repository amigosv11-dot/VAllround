# Инструкция для LEAD: Копирование и запуск бота (Часть 2)

Вы успешно находитесь на сервере! Теперь нам нужно установить Python-окружение, скопировать два файла с вашего домашнего ПК на сервер и запустить бота так, чтобы он работал даже при закрытом браузере.

## Шаг 1. Подготовка сервера (В Cloud Shell)
Прямо там, где вы сейчас находитесь (в SSH терминале `amigosv11@tg-bot-vm:~$`), скопируйте и вставьте этот блок целиком и нажмите Enter:

```bash
sudo apt update && sudo apt install -y python3-pip python3-venv tmux
mkdir -p ~/vallround_bot/cloud/config
cd ~/vallround_bot
python3 -m venv venv
source venv/bin/activate
pip install google-cloud-pubsub requests
```
*Это установит нужные библиотеки и создаст папки для файлов бота.*

---

## Шаг 2. Копирование файлов c вашего ПК на сервер
Нам нужно передать файлы `telegram_bot.py` и `telegram_config.json` с вашего компьютера Windows на облачный сервер.

Для этого **откройте ваш локальный терминал (Windows PowerShell или CMD)**, где вы работаете с проектом VAllround. Скопируйте и выполните эти две команды по очереди:

```bash
gcloud compute scp c:\Users\Владимир\Desktop\VAllround_Labs\cloud\telegram_bot.py amigosv11@tg-bot-vm:~/vallround_bot/cloud/ --zone=us-central1-f --project=vallround
```

```bash
gcloud compute scp c:\Users\Владимир\Desktop\config_memory\telegram_config.json amigosv11@tg-bot-vm:~/vallround_bot/cloud/config/ --zone=us-central1-f --project=vallround
```
*(Для этих команд gcloud на ПК должен нормально сработать, если нет — придется создать файлы прямо на сервере текстом, но SCP удобнее).*

---

## Шаг 3. Запуск бота в фоне (В Cloud Shell)
Вернитесь в **браузер (Cloud Shell)**, где открыт SSH сервера. Бот готов к запуску!
Чтобы он не умер, когда вы закроете вкладку, мы запустим его через команду `tmux` (виртуальный экран):

```bash
tmux new-session -s bot
```

Ваш экран моргнет (внизу появится зеленая полоска). Теперь вы в виртуальном "несгораемом" терминале.
Запускайте бота:

```bash
cd ~/vallround_bot
source venv/bin/activate
python cloud/telegram_bot.py
```

Как только вы увидите надпись **`🤖 VAllround Cloud Bot started...`**, проверьте его с телефона (команда `/status`). Вы великолепны!

*(Чтобы свернуть бота и оставить работать 24/7: нажмите на клавиатуре `Ctrl+B`, отпустите, и сразу нажмите `D` (detach). Вы выйдете из tmux, а бот останется крутиться внутри).*
