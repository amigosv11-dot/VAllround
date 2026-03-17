"""
memory_viewer.py — Просмотр содержимого Облачного Мозга (Firestore)
Автор: Opus
Дата: 2026-03-05

Запускай с любого ПК, где настроен gcloud, чтобы увидеть всё,
что хранится в облачной памяти проекта VAllround.

Запуск: python memory_viewer.py
Запуск с фильтром: python memory_viewer.py memory
"""

from google.cloud import firestore
import json
import sys

PROJECT_ID = "vallround"
db = firestore.Client(project=PROJECT_ID)

# Все коллекции, которые мы используем
COLLECTIONS = ["memory", "agents", "state", "resources", "history"]

def print_separator(char="─", length=60):
    print(char * length)

def view_collection(collection_name):
    """Выводит все документы из коллекции."""
    docs = db.collection(collection_name).stream()
    doc_count = 0
    
    for doc in docs:
        doc_count += 1
        data = doc.to_dict()
        print(f"\n  📄 {collection_name}/{doc.id}:")
        print_separator("·", 50)
        # Красивый вывод JSON
        formatted = json.dumps(data, indent=4, ensure_ascii=False, default=str)
        # Добавляем отступ для читаемости
        for line in formatted.split("\n"):
            print(f"     {line}")
    
    if doc_count == 0:
        print(f"  (пусто)")
    
    return doc_count

def main():
    # Фильтр по коллекции (необязательный аргумент)
    filter_collection = sys.argv[1] if len(sys.argv) > 1 else None
    
    print("=" * 60)
    print("🧠 СОДЕРЖИМОЕ ОБЛАЧНОГО МОЗГА VAllround")
    print(f"☁️  Проект: {PROJECT_ID}")
    print("=" * 60)
    
    total_docs = 0
    
    collections_to_show = [filter_collection] if filter_collection else COLLECTIONS
    
    for coll in collections_to_show:
        print(f"\n📁 Коллекция: {coll}")
        print_separator()
        count = view_collection(coll)
        total_docs += count
    
    print("\n" + "=" * 60)
    print(f"📊 Итого: {total_docs} документов в облаке.")
    print("=" * 60)

if __name__ == "__main__":
    main()
