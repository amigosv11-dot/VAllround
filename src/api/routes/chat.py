"""
Роуты чата с Gemini.
Переписки сохраняются в Firestore (коллекция 'conversations').
"""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Optional
from datetime import datetime, timezone
from src.core.firestore import list_collection, read_doc, write_doc, add_doc
from src.worker.vision import ask_gemini
from src.worker.ollama_worker import ask_ollama
from src.worker.claude_worker import ask_claude
from src.worker.local_gpt_worker import ask_local_gpt

router = APIRouter(prefix="/api/chat", tags=["chat"])


class ChatMessage(BaseModel):
    message: str
    model: Optional[str] = None  # gemini-2.0-flash | claude-sonnet-4-5 | <ollama-model>
    conversation_id: Optional[str] = None


@router.post("")
async def send_message(msg: ChatMessage):
    """Отправить сообщение и сохранить в переписку."""
    model = msg.model or "gemini-2.0-flash"
    
    # Решаем, к кому идти: Gemini / Claude / LocalGPT / Ollama
    if "gemini" in model.lower():
        result = await ask_gemini(msg.message, model)
    elif "claude" in model.lower():
        result = await ask_claude(msg.message, model)
    elif "gpt" in model.lower() or "local" in model.lower():
        result = await ask_local_gpt(msg.message, model)
    else:
        # Всё остальное — Ollama-модели
        result = await ask_ollama(msg.message, model)

    if result["status"] == "error":
        raise HTTPException(status_code=502, detail=f"LLM ошибка: {result.get('error', 'неизвестно')}")

    # Сохранить в переписку
    entry = {
        "user_message": msg.message,
        "ai_response": result["text"],
        "model": result["model"],
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

    if msg.conversation_id:
        # Добавить в существующую переписку
        conv = await read_doc("conversations", msg.conversation_id)
        if conv:
            messages = conv.get("messages", [])
            messages.append(entry)
            await write_doc("conversations", msg.conversation_id, {"messages": messages, "updated_at": entry["timestamp"]})
        conv_id = msg.conversation_id
    else:
        # Создать новую переписку
        conv_data = {
            "title": msg.message[:50],
            "messages": [entry],
            "created_at": entry["timestamp"],
            "updated_at": entry["timestamp"],
        }
        conv_id = await add_doc("conversations", conv_data)

    return {
        "response": result["text"],
        "model": result["model"],
        "conversation_id": conv_id,
    }


@router.get("/conversations")
async def list_conversations(limit: int = 20):
    """Список переписок."""
    convs = await list_collection("conversations", limit=limit)
    # Возвращаем без полных сообщений
    summaries = []
    for c in convs:
        summaries.append({
            "_id": c.get("_id"),
            "title": c.get("title", "Без названия"),
            "created_at": c.get("created_at"),
            "updated_at": c.get("updated_at"),
            "message_count": len(c.get("messages", [])),
        })
    summaries.sort(key=lambda s: s.get("updated_at", ""), reverse=True)
    return {"conversations": summaries}


@router.get("/conversations/{conv_id}")
async def get_conversation(conv_id: str):
    """Получить переписку по ID."""
    conv = await read_doc("conversations", conv_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Переписка не найдена")
    conv["_id"] = conv_id
    return conv
