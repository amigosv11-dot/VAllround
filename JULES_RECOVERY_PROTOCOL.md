# Протокол восстановления Jules (Julie)

На основе анализа терминалов, `.env` и истории сессий, я восстановил точную схему взаимодействия с агентом Jules.

## 1. Технический стек и API
Связь с «мозгом» Джулс идет через REST API Google.
- **Endpoint**: `https://jules.googleapis.com/v1alpha`
- **Auth Header**: `x-goog-api-key`
- **Основной ключ (AI Studio Tier 1)**: `AIzaSyAJ2lYaffhCSGOg9sAPPL5Gtm895kI7NOc`
- **Резервный ключ (для IDE)**: `AIzaSyC9pvaWzSCOIg1t38QAlfJ6e8VZ-fJ44q0`

## 2. Управление через CLI (jules-tool)
Для работы с ВМ Джулс используются следующие команды:
1. **Логин**: `jules login` (через браузер).
2. **Новая сессия**: 
   ```bash
   jules remote new --repo VAllround_Labs --session "Задача: запуск батч-теста PDF"
   ```
3. **Забор кода**:
   ```bash
   jules remote pull
   ```

## 3. Файлы-маяки (Context Control)
Джулс управляется через файлы в корне репозитория:
- `AGENTS.md` (или `TO_OPUS.md`): Инструкции, роли и «память» агента.
- `cloud/memory_loader.py`: Скрипт синхронизации состояния из Firestore перед началом задачи.

## 4. Успешный Workflow (Формула успеха)
1. **Push**: Вы пушите изменения в `main`.
2. **Trigger**: Отправляете промпт в Jules (Web UI или CLI).
3. **Plan**: Джулс строит план (Plan), который вы подтверждаете (`Approve plan`).
4. **Action**: Джулс выполняет код на **своей ВМ** (не e2-micro, а мощная инстанция Google).
5. **Result**: Джулс создает PR или пушит в ветку.

---
**Текущий статус**: Я (Antigravity) уже поставил задачу #18 в очередь Firestore и отправил сигнал в Pub/Sub. Если Джулс настроена на мониторинг этих каналов, она подхватит батч-тест автоматически.
