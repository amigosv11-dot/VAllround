"""
Роуты для просмотра/визуализации Firestore.
"""

from fastapi import APIRouter
from src.core.firestore import list_collections, list_collection

router = APIRouter(prefix="/api/graph", tags=["graph"])


@router.get("/collections")
async def get_collections():
    """Список всех коллекций Firestore."""
    cols = await list_collections()
    return {"collections": cols}


@router.get("/collection/{name}")
async def get_collection_docs(name: str, limit: int = 50):
    """Документы коллекции."""
    docs = await list_collection(name, limit=limit)
    return {"collection": name, "documents": docs, "count": len(docs)}
