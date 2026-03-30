"""
Обёртка Google Cloud Firestore.
Проект: vallround (основной, аккаунт 1).
Все операции — async через run_in_executor.
"""

import asyncio
import logging
from datetime import datetime, timezone
from google.cloud import firestore

logger = logging.getLogger(__name__)

# Ленивый клиент (создаётся при первом вызове)
_client: firestore.Client | None = None


def _get_client() -> firestore.Client:
    """Получить или создать Firestore-клиент."""
    global _client
    if _client is None:
        _client = firestore.Client(project="vallround")
        logger.info("[FIRESTORE] Подключение к проекту 'vallround'")
    return _client


async def read_doc(collection: str, doc_id: str) -> dict | None:
    """Прочитать документ из коллекции. Возвращает dict или None."""
    loop = asyncio.get_event_loop()
    try:
        def _read():
            ref = _get_client().collection(collection).document(doc_id)
            doc = ref.get()
            return doc.to_dict() if doc.exists else None
        return await loop.run_in_executor(None, _read)
    except Exception as e:
        logger.error(f"[FIRESTORE] Ошибка чтения {collection}/{doc_id}: {e}")
        return None


async def write_doc(collection: str, doc_id: str, data: dict, merge: bool = True) -> bool:
    """Записать/обновить документ. merge=True — обновить только указанные поля."""
    loop = asyncio.get_event_loop()
    try:
        def _write():
            ref = _get_client().collection(collection).document(doc_id)
            ref.set(data, merge=merge)
        await loop.run_in_executor(None, _write)
        logger.info(f"[FIRESTORE] Записан {collection}/{doc_id}")
        return True
    except Exception as e:
        logger.error(f"[FIRESTORE] Ошибка записи {collection}/{doc_id}: {e}")
        return False


async def add_doc(collection: str, data: dict) -> str | None:
    """Добавить документ с автоматическим ID. Возвращает ID."""
    loop = asyncio.get_event_loop()
    try:
        def _add():
            ref = _get_client().collection(collection).add(data)
            return ref[1].id  # (timestamp, doc_ref)
        doc_id = await loop.run_in_executor(None, _add)
        logger.info(f"[FIRESTORE] Добавлен {collection}/{doc_id}")
        return doc_id
    except Exception as e:
        logger.error(f"[FIRESTORE] Ошибка добавления в {collection}: {e}")
        return None


async def delete_doc(collection: str, doc_id: str) -> bool:
    """Удалить документ."""
    loop = asyncio.get_event_loop()
    try:
        def _delete():
            _get_client().collection(collection).document(doc_id).delete()
        await loop.run_in_executor(None, _delete)
        logger.info(f"[FIRESTORE] Удалён {collection}/{doc_id}")
        return True
    except Exception as e:
        logger.error(f"[FIRESTORE] Ошибка удаления {collection}/{doc_id}: {e}")
        return False


async def list_collection(collection: str, limit: int = 100) -> list[dict]:
    """Список всех документов в коллекции (с лимитом)."""
    loop = asyncio.get_event_loop()
    try:
        def _list():
            docs = _get_client().collection(collection).limit(limit).stream()
            result = []
            for doc in docs:
                item = doc.to_dict()
                item["_id"] = doc.id
                result.append(item)
            return result
        return await loop.run_in_executor(None, _list)
    except Exception as e:
        logger.error(f"[FIRESTORE] Ошибка чтения коллекции {collection}: {e}")
        return []


async def list_collections() -> list[str]:
    """Список всех коллекций в базе."""
    loop = asyncio.get_event_loop()
    try:
        def _list_cols():
            return [col.id for col in _get_client().collections()]
        return await loop.run_in_executor(None, _list_cols)
    except Exception as e:
        logger.error(f"[FIRESTORE] Ошибка перечисления коллекций: {e}")
        return []


async def log_event(event_type: str, details: dict) -> str | None:
    """Записать событие в коллекцию 'history'."""
    event = {
        "type": event_type,
        "details": details,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    return await add_doc("history", event)
