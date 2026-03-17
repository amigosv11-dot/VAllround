import os
from google.cloud import firestore

PROJECT_ID = "vallround"

def fetch_tasks():
    try:
        db = firestore.Client(project=PROJECT_ID)
        doc_ref = db.collection("state").document("active_tasks")
        doc = doc_ref.get()
        
        if doc.exists:
            data = doc.to_dict()
            tasks = data.get("задачи", [])
            print("====================================")
            print("📋 АКТИВНЫЕ ЗАДАЧИ ИЗ ОБЛАКА")
            print("====================================")
            
            # Список задач для скрытия (выполнено)
            completed_ids = [2, 3, 5]
            
            bounty_count = 0
            has_tasks = False
            
            for t in tasks:
                tid = t.get('id')
                task_text = t.get('задача', '')
                status = t.get('статус', '')
                
                # 1. Пропускаем те, что мы точно знаем что выполнены (по вашему запросу)
                if tid in completed_ids or status == "выполнено":
                    continue
                
                # 2. Схлопываем спам от Охотника за баунти
                if "Охотник нашел" in task_text:
                    bounty_count += 1
                    continue
                
                has_tasks = True
                print(f"ID: {tid}")
                print(f"Задача: {task_text}")
                print(f"Исполнитель: {t.get('исполнитель', 'Не назначен')}")
                print(f"Статус: {status}")
                print("-" * 36)
            
            # 3. Выводим сгруппированных лидов
            if bounty_count > 0:
                print(f"🔹 НАЙДЕНО ЛИДОВ (БАУНТИ): {bounty_count} шт. (см. bounty_hunter_log.md)")
                print("-" * 36)
                has_tasks = True

            if not has_tasks:
                print("Активных невыполненных задач нет.")
                
            print("\nТакже проверяю статус последней рабочей сессии:")
            status_ref = db.collection("state").document("current_status").get()
            if status_ref.exists:
                status = status_ref.to_dict()
                print(f"👉 Последний агент: {status.get('last_agent')}")
                print(f"👉 Что сделать дальше: {status.get('next')}")
        else:
            print("Документ 'active_tasks' не найден в базе данных.")
            
    except Exception as e:
        print(f"Произошла ошибка при получении данных: {e}")

if __name__ == "__main__":
    fetch_tasks()
