# VAllround v3 — Управленческий центр AI-агентов

Мультимодельный дашборд управления AI-инфраструктурой. Поддержка Gemini, Claude, Ollama, LocalGPT.

## Возможности

- 📊 **Обзор системы** — виртуальные машины, статистика, события в реальном времени
- 📋 **Управление задачами** — OCR, чат, TTS
- 💬 **Чат с AI** — Claude Opus/Sonnet/Haiku, Gemini Flash, LocalGPT
- 🗄️ **Firestore** — браузер коллекций и документов
- 🤖 **Модели Ollama** — установка, поиск, управление
- 📜 **История событий** — полная хронология

## Стек

| Компонент | Технология |
|-----------|-----------|
| Frontend  | Vanilla HTML/CSS/JS, Inter font |
| Backend   | Python FastAPI |
| AI        | Gemini, Claude, Ollama, LocalGPT |
| DB        | Google Firestore |
| Deploy    | GCP / GitHub Pages (статика) |

## Быстрый старт

```bash
# Бэкенд
pip install -r requirements.txt
python -m src.api.main

# Фронтенд (открой в браузере)
open src/dashboard/index.html
```

## Структура

```
src/
├── api/          # FastAPI бэкенд
│   ├── routes/   # chat, tasks, models, history, graph
│   └── main.py
├── core/         # Firestore, health-check, VPN mesh
├── dashboard/    # Фронтенд (HTML/CSS/JS)
├── orchestrator/ # Бот-оркестратор
└── worker/       # AI-воркеры (Claude, Ollama, Vision, LocalGPT)
```

## Лицензия

MIT
