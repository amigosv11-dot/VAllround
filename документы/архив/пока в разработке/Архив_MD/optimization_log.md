# Optimization Log & Agent Suggestions

## 2026-02-01

### First Opening Analysis

**Time**: 2026-02-01T00:24:33+06:00
**Status**: Initial Analysis

#### можете предложить Клоду

1. **Интеграция семантического поиска (SQLite Vector Search)**:
   - В текущей архитектуре базы данных `construction_tracker.db` можно внедрить легковесный векторный поиск с помощью расширения `sqlite-vec` или `sqlite-vss`.
   - **Зачем**: Это позволит искать KKS коды не только по точному совпадению, но и по смыслу в описании (например, "освещение турбинного цеха" найдет соответствующие коды, даже если в описании нет точных слов).
   - **Реализация**: Добавить колонку для эмбеддингов в таблицу `equipment` или `documents` и использовать локальную модель (например, `all-MiniLM-L6-v2`) для генерации векторов.

2. **Оптимизация Volodka Agent (Native JSON Output)**:
   - В файле `volodka_agent_v3.py` (строки 87-100) вы используете текстовый промпт с просьбой вернуть CSV, а затем парсите его вручную.
   - **Улучшение**: Используйте нативный режим `response_mime_type="application/json"` в Gemini API. Это гарантирует валидный JSON на выходе, устраняет ошибки парсинга regex и позволяет задать жесткую схему (Schema) для полей `kks`, `type`, `description`.
   - **Прирост**: Снижение количества ошибок парсинга и повторных запросов.

3. **Автоматизация через Watchdog**:
   - Вместо ручного запуска скриптов или периодического поллинга, предлагаю внедрить библиотеку `watchdog`.
   - **Идея**: Создать фоновый процесс, который следит за папкой `02_WD`. При появлении нового PDF-файла он автоматически вызывает `volodka_agent` только для этого файла.
   - **Эффект**: Система станет полностью реактивной ("положил файл -> получил результат").

4. **Оптимизация БД (WAL Mode)**:
   - Для повышения производительности при одновременной работе нескольких агентов (Writer + Readers), переключите SQLite в режим WAL: `PRAGMA journal_mode = WAL;`. Это разблокирует читателей во время записи.

### History of Improvements

| Date | Suggestion | Status | Implementation Details |
| --- | --- | --- | --- |
| 2026-02-01 | SQLite Vector Search | Running Nightly Tests | Started `night_test_runner.py` in `_Dev_Nightly`. |
| 2026-02-01 | Gemini Native JSON | Running Nightly Tests | validating `gemini-2.5-flash` on sample PDFs. |
| 2026-02-01 | Watchdog Automation | Proposed | - |
| 2026-02-01 | SQLite WAL Mode | Proposed | - |
