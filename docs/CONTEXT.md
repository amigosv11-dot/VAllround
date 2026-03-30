# 📋 VAllround v3 — Полный контекст проекта

> **Дата:** 2026-03-26  
> **Автор контекста:** Antigravity (аккаунт 1)  
> **Для:** Себя и Opus-агентов на аккаунтах 2 и 3

---

## 🎯 Что такое VAllround

Система управления AI-агентами и задачами на базе **3 виртуальных машин Google Cloud**, связанных приватной **WireGuard VPN-сетью**. Включает:
- **Telegram-бот** — управление с телефона
- **Веб-дашборд** — тёмная тема, 5 страниц, автообновление
- **REST API** — FastAPI, порт 8000
- **Воркеры** — Gemini Vision OCR обработка PDF
- **Firestore** — единая база данных

**Бюджет:** ~$10/мес + бесплатные лимиты GCP (3 аккаунта).

---

## 🖥 Инфраструктура

### Устройства VPN-сети

| Устройство | VPN IP | Роль | Порты |
|-----------|--------|------|-------|
| **ВМ 1** | `10.66.66.1` | Штаб: Telegram-бот + REST API + Firestore | 8080, 8000 |
| **ВМ 2** | `10.66.66.2` | Воркер: Gemini Vision OCR | 8080, 8081 |
| **ВМ 3** | `10.66.66.3` | Воркер + VPN-шлюз (для ПК/телефона) | 8080, 8081 |
| **ПК** | `10.66.66.10` | Рабочий компьютер (через ВМ 3) | — |
| **Телефон** | `10.66.66.20` | Мобильное приложение (через ВМ 3) | — |

### Аккаунты GCP

| # | Email | GCP Project | ВМ | IP ВМ |
|---|-------|-------------|-----|-------|
| 1 | `amigosv11@gmail.com` | `vallround` | ВМ 1 | `34.42.65.218` |
| 2 | `vl.vl.saltykov@gmail.com` | `labsallround` | ВМ 2 | — |
| 3 | `tvinarena123@gmail.com` | `LLMpro` | ВМ 3 | `34.171.162.125` |

### Порты

| Порт | Сервис | Где работает |
|------|--------|-------------|
| 8080 | Health-сервер (/health) | Все ВМ |
| 8081 | Task receiver (POST /task) | ВМ 2, ВМ 3 |
| 8000 | REST API (FastAPI) | ВМ 1 |
| 51820 | WireGuard VPN | ВМ 1 (сервер) |
| 51821 | WireGuard VPN | ВМ 3 (шлюз) |

---

## 📁 Структура проекта (34 файла)

```
C:\Users\Владимир\Desktop\VAllround\
├── .env                           # Ключи, токены (НЕ коммитить)
├── requirements.txt               # python-telegram-bot, fastapi, aiohttp, google-genai, etc.
│
├── src/
│   ├── __init__.py
│   ├── config/
│   │   ├── __init__.py
│   │   └── settings.py            # VPN_DEVICES, ACCOUNTS, API_KEYS, TELEGRAM, порты
│   │
│   ├── core/
│   │   ├── __init__.py
│   │   ├── vpn_mesh.py            # ping_peer, check_health, check_full_mesh, get_mesh_status_text
│   │   ├── health.py              # aiohttp :8080 — GET /health, GET /ready
│   │   └── firestore.py           # read_doc, write_doc, add_doc, delete_doc, list_collection, log_event
│   │
│   ├── orchestrator/              # ЗАПУСКАЕТСЯ НА ВМ 1
│   │   ├── __init__.py
│   │   └── bot.py                 # Telegram-бот: /start, /mesh, /web
│   │
│   ├── worker/                    # ЗАПУСКАЕТСЯ НА ВМ 2 и ВМ 3
│   │   ├── __init__.py
│   │   ├── vision.py              # Gemini Flash Vision OCR (round-robin ключей)
│   │   ├── task_receiver.py       # aiohttp :8081 — POST /task, GET /status
│   │   └── main.py                # Точка входа: health + receiver + цикл обработки
│   │
│   ├── api/                       # ЗАПУСКАЕТСЯ НА ВМ 1
│   │   ├── __init__.py
│   │   ├── main.py                # FastAPI :8000, подключает все роуты + раздаёт дашборд
│   │   └── routes/
│   │       ├── __init__.py
│   │       ├── tasks.py           # GET/POST /api/tasks, GET/DELETE /api/tasks/{id}
│   │       ├── history.py         # GET /api/history
│   │       ├── chat.py            # POST /api/chat, GET /api/chat/conversations
│   │       └── graph.py           # GET /api/graph/collections, /api/graph/collection/{name}
│   │
│   └── dashboard/                 # Статический фронтенд (раздаётся через FastAPI)
│       ├── index.html             # 5 страниц: обзор, задачи, чат, история, БД
│       ├── css/styles.css         # Тёмная тема, #0d1117 / #161b22, шрифт Inter
│       └── js/app.js              # Навигация, API-вызовы, чат, автообновление 30с
│
├── deploy/
│   ├── setup_vm.sh                # sudo bash setup_vm.sh <orchestrator|worker|gateway>
│   └── systemd/
│       ├── vallround-bot.service  # Telegram-бот (ВМ 1)
│       ├── vallround-api.service  # FastAPI (ВМ 1)
│       └── vallround-worker.service # Воркер (ВМ 2, ВМ 3)
│
└── docs/
    ├── CONTEXT.md                 # ← ВЫ ЗДЕСЬ — полная архитектура
    ├── HANDOFF.md                 # 🔴 ПЕРЕДАЧА ДЕЛ — читай при старте!
    ├── DECISIONS_LOG.md           # Хронология решений
    ├── OPUS_TASKS.md              # Задания для Opus-агентов
    └── AUDIT_INSTRUCTIONS_FOR_GEMINI.md  # Задание для Джемини
```

### Облачные данные
- **Полный дамп Firestore:** `C:\Users\Владимир\Desktop\VAllround_Labs\cloud_full_dump.json` (78 КБ)
- Ценные коллекции: `memory` (15 уроков), `agents` (6 профилей), `resources` (GCP лимиты)
- Мусор: `daily_quotas` (нули), `parsing_history` (начинаем с 0)

---

## 🔑 API-ключи Gemini (AI Studio)

Используются ключи из `.env`, ротация round-robin в `src/worker/vision.py`:

| ID | Переменная | Статус |
|----|-----------|--------|
| flash1 | `GEMINI_API_KEY` | ✅ Заполнен |
| flash2 | `GEMINI_API_KEY_2` | ⬜ Пусто |
| flash4 | `GEMINI_API_KEY_4` | ⬜ Пусто |
| flash5 | `GEMINI_API_KEY_5` | ⬜ Пусто |

Модели:
- `gemini-2.0-flash` — основная (массовая)
- `gemini-2.0-flash-lite` — дешёвая
- `gemini-2.5-pro-preview-03-25` — сложные задачи (ограниченно)

---

## 📡 API Endpoints (полный список)

Все требуют заголовок `X-Api-Key: vallround-api-key-2026` (кроме /api/health):

| Метод | Endpoint | Описание |
|-------|----------|----------|
| GET | `/api/health` | Статус API (без авторизации) |
| GET | `/api/dashboard` | Сводка: ВМ-статусы, количество online |
| GET | `/api/vms` | Полный mesh-статус всех 5 устройств |
| GET | `/api/tasks` | Список задач из Firestore |
| POST | `/api/tasks` | Создать задачу `{type, payload, priority, target_vm}` |
| GET | `/api/tasks/{id}` | Задача по ID |
| DELETE | `/api/tasks/{id}` | Удалить задачу |
| GET | `/api/history` | Хронология событий |
| POST | `/api/chat` | Сообщение Gemini `{message, model, conversation_id}` |
| GET | `/api/chat/conversations` | Список переписок |
| GET | `/api/chat/conversations/{id}` | Переписка по ID |
| GET | `/api/graph/collections` | Коллекции Firestore |
| GET | `/api/graph/collection/{name}` | Документы коллекции |

---

## 🚀 Как запускать

### Локально (разработка)
```bash
cd C:\Users\Владимир\Desktop\VAllround
pip install -r requirements.txt

# API
uvicorn src.api.main:app --host 0.0.0.0 --port 8000 --reload

# Бот
python -m src.orchestrator.bot

# Воркер
python -m src.worker.main
```

### На ВМ (продакшен)
```bash
# Залить код
scp -r VAllround/ user@<vm-ip>:~/

# SSH → запустить скрипт
ssh user@<vm-ip>
cd ~/VAllround
sudo bash deploy/setup_vm.sh orchestrator   # ← для ВМ 1
sudo bash deploy/setup_vm.sh worker         # ← для ВМ 2 и ВМ 3
```

---

## ✅ Что сделано

| Компонент | Статус | Комментарий |
|-----------|--------|-------------|
| Конфигурация (settings.py) | ✅ | VPN, аккаунты, ключи, порты |
| VPN Mesh (vpn_mesh.py) | ✅ | Ping + HTTP health всех 5 устройств |
| Health-сервер (health.py) | ✅ | aiohttp :8080, статус + аптайм + очередь |
| Firestore (firestore.py) | ✅ | Полный async CRUD + log_event |
| Telegram-бот (bot.py) | ✅ | /start, /mesh, /web + клавиатура |
| REST API (main.py + routes/) | ✅ | 13 эндпоинтов, авторизация по API-ключу |
| Vision OCR (vision.py) | ✅ | PDF → текст через Gemini, round-robin ключей |
| Task Receiver (task_receiver.py) | ✅ | POST /task → asyncio.Queue |
| Worker (main.py) | ✅ | health + receiver + цикл обработки |
| Дашборд (dashboard/) | ✅ | 5 страниц, тёмная тема, автообновление |
| Systemd-юниты | ✅ | bot, api, worker — автозапуск |
| Setup-скрипт | ✅ | setup_vm.sh с ролями |

---

## ⬜ Что осталось

1. **Деплой на ВМ** — залить код и запустить `setup_vm.sh`
2. **Проверка VPN** — убедиться что все 3 ВМ пингуют друг друга
3. **PWA для телефона** — `mobile/` (отправка задач, статус, чат)
4. **Nginx** на ВМ 3 — для проксирования дашборда наружу
5. **Расширение бота** — больше команд (квоты, задачи, статистика)
6. **Мониторинг квот** — отслеживание расхода API-ключей

---

## 🔧 Что нужно знать Opus-агентам

### Для Opus на Аккаунте 2 (ВМ 2, Worker):
- Код воркера уже написан (`src/worker/`)
- Нужно только **деплоить на ВМ 2**: залить код, запустить `setup_vm.sh worker`
- Firestore идёт через проект `vallround` (аккаунт 1), нужен service account key или cross-project доступ
- Если нужны **дополнительные возможности воркера** — расширяй `vision.py`

### Для Opus на Аккаунте 3 (ВМ 3, Worker+Gateway):
- ВМ 3 = воркер + VPN-шлюз для ПК/телефона
- Тот же код воркера что на ВМ 2
- Дополнительно можно настроить **nginx** для раздачи дашборда
- PWA (`mobile/`) ещё не создан — можно взять на себя

### Важные архитектурные решения:
1. **API-ключи** — только AI Studio, НЕ Vertex AI (изоляция от GCP квот)
2. **Firestore** — единая БД в проекте `vallround` (аккаунт 1)
3. **Авторизация API** — через заголовок `X-Api-Key`
4. **Дашборд** — чистый HTML/CSS/JS, без фреймворков
5. **Воркер** — два порта: health (8080) + task receiver (8081)
