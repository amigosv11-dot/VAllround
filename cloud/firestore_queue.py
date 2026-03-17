import os
from google.cloud import firestore

class TaskQueue:
    """
    Управляет очередью задач OCR в Firestore.
    Собирает файлы с ocr_pending=1 и раздает их воркерам.
    """
    def __init__(self, project_id: str = "vallround"):
        # Предполагаем, что GOOGLE_APPLICATION_CREDENTIALS уже настроен в окружении
        self.db = firestore.Client(project=project_id)
        self.collection_name = "parsing_history"

    def get_batch(self, limit: int = 15, agent_type: str = "flash") -> list:
        """
        Получает пакет задач из очереди, атомарно помечая их 'in_progress'.
        """
        # В Firestore сложнее сделать атомарный pop, но можно использовать транзакции 
        # или пакетные операции. Для упрощения MVP сделаем выборку и блокировку.
        tasks_ref = self.db.collection(self.collection_name)
        
        # Получаем только те, которые требуют OCR и не заблокированы
        query = tasks_ref.where("ocr_pending", "==", 1).where("status", "==", "pending")
        
        # Если это Sonnet, берем только needs_vision=1
        if agent_type == "sonnet":
            query = query.where("needs_vision", "==", 1)
            
        docs = query.limit(limit).stream()
        
        batch_tasks = []
        batch = self.db.batch()
        
        for doc in docs:
            data = doc.to_dict()
            data['id'] = doc.id
            batch_tasks.append(data)
            
            # Помечаем, что задача взята
            batch.update(doc.reference, {
                "status": "in_progress",
                "assigned_to": agent_type
            })
            
        if batch_tasks:
            batch.commit()
            
        return batch_tasks

    def mark_completed(self, task_id: str, result_path: str, tokens_used: int):
        """
        Помечает задачу как выполненную.
        """
        doc_ref = self.db.collection(self.collection_name).document(task_id)
        doc_ref.update({
            "ocr_pending": 0,
            "status": "completed",
            "result_path": result_path,
            "tokens_used": tokens_used
        })

    def mark_failed(self, task_id: str, error_msg: str):
        """
        Помечает задачу как неуспешную.
        """
        doc_ref = self.db.collection(self.collection_name).document(task_id)
        doc_ref.update({
            "status": "pending",  # Возвращаем в очередь
            "ocr_failed": 1,
            "error": error_msg
        })

if __name__ == "__main__":
    print("TaskQueue module ready.")
