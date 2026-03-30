"""
Роуты задач: CRUD через Firestore.
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from typing import Optional
from datetime import datetime, timezone
from src.core.firestore import list_collection, read_doc, write_doc, add_doc, delete_doc

router = APIRouter(prefix="/api/tasks", tags=["tasks"])


class TaskCreate(BaseModel):
    type: str = "ocr"  # ocr | chat | custom
    payload: dict = {}
    priority: int = 5
    target_vm: Optional[str] = None


@router.get("")
async def list_tasks(limit: int = 50):
    """Список задач из Firestore."""
    tasks = await list_collection("tasks", limit=limit)
    return {"tasks": tasks, "count": len(tasks)}


@router.post("")
async def create_task(task: TaskCreate):
    """Создать новую задачу."""
    data = {
        "type": task.type,
        "payload": task.payload,
        "priority": task.priority,
        "target_vm": task.target_vm,
        "status": "pending",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    doc_id = await add_doc("tasks", data)
    if not doc_id:
        raise HTTPException(status_code=500, detail="Не удалось создать задачу")
    data["_id"] = doc_id
    return {"task": data}


@router.get("/{task_id}")
async def get_task(task_id: str):
    """Получить задачу по ID."""
    task = await read_doc("tasks", task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Задача не найдена")
    task["_id"] = task_id
    return task


@router.delete("/{task_id}")
async def cancel_task(task_id: str):
    """Удалить/отменить задачу."""
    ok = await delete_doc("tasks", task_id)
    if not ok:
        raise HTTPException(status_code=500, detail="Не удалось удалить задачу")
    return {"status": "deleted", "task_id": task_id}
