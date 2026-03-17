# Nightly Optimization Test Report
**Date**: 2026-02-01 03:16:39

## 1. Gemini Native JSON Extraction
### Gemini Native JSON Test
Found 2 PDF files.

#### Processing: RPR.0120.20UJA.0.EW.LH0018.S0001=C02.pdf
- ✅ Success: Found 1 items
  - `20UJA` (room)

#### Processing: RPR.0120.20UJA.0.EW.LH0018.V0001=C02.pdf
- ✅ Success: Found 1 items
  - `20UJA` (room)

**Total KKS found**: 2
**Duration**: 27.71s

---

## 2. SQLite Vector Search
### SQLite Vector Search Test
🚀 Запуск теста SQLite Vector Search

📦 Индексация данных...
✅ Данные готовы.

🔍 Поиск по смыслу: 'где находится свет?'
   Score: 0.5473 | 00LAB10GH002 | Вытяжной вентилятор вспомогательного корпуса
   Score: 0.5268 | 30KKA10BB001 | Резервный дизель-генератор
   Score: 0.5235 | 10CYA01AP001 | Освещение коридора безопасности

🔍 Поиск по смыслу: 'противопожарная защита'
   Score: 0.6606 | 00CJA10AA001 | Шкаф управления пожарной сигнализацией
   Score: 0.6475 | 20LBA10GH001 | Система вентиляции реакторного зала
   Score: 0.6468 | 10CYA01AP001 | Освещение коридора безопасности

🔍 Поиск по смыслу: 'вентиляция реактора'
   Score: 0.8578 | 20LBA10GH001 | Система вентиляции реакторного зала
   Score: 0.7128 | 00LAB10GH002 | Вытяжной вентилятор вспомогательного корпуса
   Score: 0.6292 | 30KKA10BB001 | Резервный дизель-генератор

🏁 Тест завершен.


✅ Vector search test completed successfully.