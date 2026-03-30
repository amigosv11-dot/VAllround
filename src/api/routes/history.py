"""
Роуты истории событий.
"""

from fastapi import APIRouter
from src.core.firestore import list_collection

router = APIRouter(prefix="/api/history", tags=["history"])


@router.get("")
async def get_history(limit: int = 100):
    """Хронология событий из коллекции 'history'."""
    events = await list_collection("history", limit=limit)
    # Сортируем по timestamp (новые сверху)
    events.sort(key=lambda e: e.get("timestamp", ""), reverse=True)
    return {"events": events, "count": len(events)}
