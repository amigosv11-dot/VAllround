# 🎯 Задачи для Opus-агентов

> Этот файл содержит готовые задания для Opus-агентов на аккаунтах 2 и 3.
> Код **уже написан** Antigravity. Основная задача — **деплой и расширение**.

---

## Opus #1 — Аккаунт 2 (ВМ 2, Воркер)

### Что уже готово:
- Весь код воркера в `src/worker/` (vision.py, task_receiver.py, main.py)
- Health-сервер в `src/core/health.py`
- Firestore-обёртка в `src/core/firestore.py`
- Systemd-юнит `deploy/systemd/vallround-worker.service`
- Скрипт настройки `deploy/setup_vm.sh`

### Что тебе нужно сделать:

1. **Деплой на ВМ 2:**
   ```bash
   # Загрузить код на ВМ 2
   scp -r VAllround/ user@<vm2-ip>:~/
   
   # SSH на ВМ 2
   ssh user@<vm2-ip>
   cd ~/VAllround
   
   # Заполнить .env реальными ключами
   nano .env
   
   # Запустить настройку
   sudo bash deploy/setup_vm.sh worker
   ```

2. **Проверить:**
   - `curl http://10.66.66.2:8080/health` → должен вернуть JSON со статусом
   - `curl http://10.66.66.2:8081/status` → размер очереди
   - `curl -X POST http://10.66.66.2:8081/task -H "Content-Type: application/json" -d '{"type":"chat","payload":{"question":"Привет!"}}'`

3. **Опционально — расширить воркера:**
   - Добавить обработку изображений (не только PDF)
   - Добавить батч-обработку (несколько PDF в одной задаче)
   - Добавить отчётность в Telegram при завершении задачи

---

## Opus #2 — Аккаунт 3 (ВМ 3, Воркер + Шлюз)

### Что уже готово:
- Всё то же что для ВМ 2 (воркер)
- Дашборд в `src/dashboard/` (HTML/CSS/JS)
- Все API-роуты в `src/api/routes/`

### Что тебе нужно сделать:

1. **Деплой воркера на ВМ 3** (аналогично ВМ 2)

2. **Настроить nginx** для раздачи дашборда:
   ```nginx
   server {
       listen 80;
       server_name _;
       
       # Статика дашборда
       location / {
           root /home/vallround/VAllround/src/dashboard;
           index index.html;
           try_files $uri $uri/ /index.html;
       }
       
       # Проксирование API на ВМ 1
       location /api/ {
           proxy_pass http://10.66.66.1:8000;
           proxy_set_header Host $host;
           proxy_set_header X-Real-IP $remote_addr;
       }
   }
   ```

3. **Создать PWA для телефона** (`mobile/`):
   - `mobile/index.html` — интерфейс: отправка задач, статус, чат
   - `mobile/manifest.json` — иконка, название, theme_color
   - `mobile/js/app.js` — API-вызовы через VPN
   - Работает через браузер телефона (VPN IP: 10.66.66.20)

4. **Проверить:**
   - Дашборд: `http://10.66.66.3/` (через nginx)
   - Воркер: `http://10.66.66.3:8080/health`
   - PWA: `http://10.66.66.3/mobile/`

---

## Общие замечания для всех Opus

1. **Читай `docs/CONTEXT.md`** — полное описание архитектуры
2. **Firestore** подключается к проекту `vallround` (аккаунт 1). Нужен service account key или Firebase Admin SDK
3. **API-ключ** для REST API: `vallround-api-key-2026` (заголовок `X-Api-Key`)
4. **VPN** должен работать до начала деплоя. Проверь: `ping 10.66.66.1`
5. **Все комментарии и отчёты — на русском языке**
