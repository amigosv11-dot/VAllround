"""
memory_loader.py — Чтение памяти из Firestore при старте сессии
Автор: Opus
Дата: 2026-03-05

Этот скрипт запускается АВТОМАТИЧЕСКИ при старте агента в Antigravity
(через workflow /cloud-sync). Он читает все ключевые данные из облака
и выводит их в терминал, чтобы агент сразу имел полный контекст.

Запуск вручную: python memory_loader.py
"""

from google.cloud import firestore
import json
import sys

PROJECT_ID = "vallround"
db = firestore.Client(project=PROJECT_ID)

def read_doc(collection, doc_id):
    """Читает один документ из Firestore."""
    try:
        doc = db.collection(collection).document(doc_id).get()
        if doc.exists:
            return doc.to_dict()
        return None
    except Exception as e:
        print(f"⚠️ Ошибка чтения {collection}/{doc_id}: {e}")
        return None

def main():
    print("=" * 60)
    print("🧠 ЗАГРУЗКА ОБЛАЧНОЙ ПАМЯТИ VAllround")
    print("=" * 60)

    # 1. Текущий статус — самое важное
    status = read_doc("state", "current_status")
    if status:
        print(f"\n📊 ТЕКУЩИЙ СТАТУС:")
        print(f"   Последний агент: {status.get('last_agent', '?')}")
        print(f"   Дата: {status.get('last_date', '?')}")
        print(f"   Сделано: {status.get('done', '?')}")
        print(f"   Следующий шаг: {status.get('next', '?')}")
        blockers = status.get('blockers')
        if blockers:
            print(f"   ⚠️ БЛОКЕРЫ: {blockers}")
    else:
        print("\n⚠️ Статус не найден в облаке!")

    # 2. Активные задачи
    tasks = read_doc("state", "active_tasks")
    if tasks and "задачи" in tasks:
        print(f"\n📋 АКТИВНЫЕ ЗАДАЧИ ({len(tasks['задачи'])}):")
        for t in tasks["задачи"]:
            icon = "✅" if t.get("статус") == "выполнено" else "🔄" if t.get("статус") == "выполняется" else "⏳"
            print(f"   {icon} [{t.get('исполнитель', '?')}] {t.get('задача', '?')}")

    # 3. Правила
    rules = read_doc("memory", "rules")
    if rules:
        print(f"\n📏 ПРАВИЛА:")
        print(f"   Язык: {rules.get('язык', '?')}")
        print(f"   Бюджет: {rules.get('бюджет', '?')}")
        if "принципы" in rules:
            for p in rules["принципы"]:
                print(f"   • {p}")

    # 4. Уроки (последние 3)
    lessons = read_doc("memory", "lessons")
    if lessons and "записи" in lessons:
        recent = lessons["записи"][-3:]
        print(f"\n💡 ПОСЛЕДНИЕ УРОКИ:")
        for l in recent:
            print(f"   [{l.get('дата', '?')}] {l.get('урок', '?')} — {l.get('автор', '?')}")

    print("\n" + "=" * 60)
    print("✅ Память загружена. Агент готов к работе.")
    print("=" * 60)

if __name__ == "__main__":
    main()
