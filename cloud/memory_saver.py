"""
memory_saver.py — Инкрементальное сохранение изменений в Firestore
Автор: Opus
Дата: 2026-03-05

Этот скрипт запускается при ЗАВЕРШЕНИИ сессии агента (или по требованию).
Он обновляет ТОЛЬКО изменившиеся поля, не перезаписывая всю базу.

Использует Firestore merge=True — обновляет только указанные поля,
остальные остаются нетронутыми.

Запуск: python memory_saver.py
"""

from google.cloud import firestore
import datetime
import json
import sys

PROJECT_ID = "vallround"
db = firestore.Client(project=PROJECT_ID)

def update_status(agent_name, done_text, next_text, blockers=None):
    """Обновляет ТОЛЬКО статус (не трогая остальные коллекции)."""
    data = {
        "last_agent": agent_name,
        "last_date": datetime.datetime.now().isoformat(),
        "done": done_text,
        "next": next_text,
        "blockers": blockers
    }
    db.collection("state").document("current_status").set(data, merge=True)
    print(f"✅ Статус обновлён (агент: {agent_name})")

def add_lesson(lesson_text, author):
    """Добавляет ОДИН урок в массив (не перезаписывая старые)."""
    doc_ref = db.collection("memory").document("lessons")
    doc = doc_ref.get()
    
    new_lesson = {
        "дата": datetime.datetime.now().strftime("%Y-%m-%d"),
        "урок": lesson_text,
        "автор": author
    }
    
    if doc.exists:
        lessons = doc.to_dict()
        entries = lessons.get("записи", [])
        entries.append(new_lesson)
        doc_ref.set({"записи": entries}, merge=True)
    else:
        doc_ref.set({"записи": [new_lesson]})
    
    print(f"✅ Урок добавлен: '{lesson_text[:50]}...'")

def add_task(task_text, executor):
    """Добавляет задачу в active_tasks (не перезаписывая старые)."""
    doc_ref = db.collection("state").document("active_tasks")
    doc = doc_ref.get()
    
    if doc.exists:
        data = doc.to_dict()
        tasks = data.get("задачи", [])
        new_id = max([t.get("id", 0) for t in tasks], default=0) + 1
    else:
        tasks = []
        new_id = 1
    
    tasks.append({
        "id": new_id,
        "задача": task_text,
        "статус": "ожидает",
        "исполнитель": executor
    })
    
    doc_ref.set({"задачи": tasks}, merge=True)
    print(f"✅ Задача #{new_id} добавлена: '{task_text[:50]}...'")

def complete_task(task_id):
    """Помечает задачу как выполненную."""
    doc_ref = db.collection("state").document("active_tasks")
    doc = doc_ref.get()
    
    if doc.exists:
        data = doc.to_dict()
        tasks = data.get("задачи", [])
        for t in tasks:
            if t.get("id") == task_id:
                t["статус"] = "выполнено"
                print(f"✅ Задача #{task_id} помечена как выполненная")
                break
        doc_ref.set({"задачи": tasks}, merge=True)

def update_field(collection, doc_id, field_path, value):
    """Обновляет одно конкретное поле в любом документе."""
    db.collection(collection).document(doc_id).set(
        {field_path: value}, merge=True
    )
    print(f"✅ Обновлено: {collection}/{doc_id}.{field_path}")

# --- Интерактивный режим ---
def interactive():
    print("=" * 50)
    print("💾 СОХРАНЕНИЕ В ОБЛАЧНУЮ ПАМЯТЬ")
    print("=" * 50)
    print("Что сохранить?")
    print("  1. Обновить статус (что сделано / что дальше)")
    print("  2. Добавить урок")
    print("  3. Добавить задачу")
    print("  4. Завершить задачу")
    print("  0. Выход")
    
    choice = input("\n> ").strip()
    
    if choice == "1":
        agent = input("Кто работал? (opus/gemini/lead): ").strip()
        done = input("Что сделано: ").strip()
        next_step = input("Что дальше: ").strip()
        blockers = input("Блокеры (Enter если нет): ").strip() or None
        update_status(agent, done, next_step, blockers)
    
    elif choice == "2":
        lesson = input("Урок: ").strip()
        author = input("Автор: ").strip()
        add_lesson(lesson, author)
    
    elif choice == "3":
        task = input("Задача: ").strip()
        executor = input("Исполнитель: ").strip()
        add_task(task, executor)
    
    elif choice == "4":
        task_id = int(input("ID задачи: ").strip())
        complete_task(task_id)

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--auto":
        # Автоматический режим для workflow
        # Использование: python memory_saver.py --auto "Opus" "Написал brain_init.py" "Залить данные"
        if len(sys.argv) >= 5:
            update_status(sys.argv[2], sys.argv[3], sys.argv[4])
        else:
            print("Использование: python memory_saver.py --auto <агент> <сделано> <следующий_шаг>")
    else:
        interactive()
