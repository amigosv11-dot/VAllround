"""
Claude Worker — работа с моделями Anthropic Claude (claude-sonnet-4-5, claude-opus-4 и др.).
Требует: pip install anthropic
Ключ: ANTHROPIC_API_KEY в .env
"""

import logging
import os
import httpx

logger = logging.getLogger(__name__)

ANTHROPIC_API_URL = "https://api.anthropic.com/v1/messages"

# Доступные модели Claude с псевдонимами
CLAUDE_MODELS = {
    "claude-sonnet-4-5": "claude-sonnet-4-5-20251219",
    "claude-opus-4":     "claude-opus-4-20250514",
    "claude-haiku-3-5":  "claude-haiku-3-5-20241022",
    # Короткие псевдонимы
    "claude-sonnet":     "claude-sonnet-4-5-20251219",
    "claude-opus":       "claude-opus-4-20250514",
    "claude-haiku":      "claude-haiku-3-5-20241022",
}

# Модель по умолчанию
DEFAULT_CLAUDE_MODEL = "claude-opus-4-20250514"


def _resolve_model(model: str) -> str:
    """Превращает короткое имя в полный идентификатор модели."""
    return CLAUDE_MODELS.get(model, model)


async def ask_claude(question: str, model: str = None, conversation_history: list = None) -> dict:
    """
    Запрос к Claude через Anthropic HTTP API.
    
    conversation_history: список словарей [{"role": "user"/"assistant", "content": "..."}]
    Возвращает: {"text": ..., "model": ..., "status": "ok"|"error", "error": ...}
    """
    api_key = os.getenv("ANTHROPIC_API_KEY", "")
    if not api_key:
        return {
            "text": "",
            "model": model or DEFAULT_CLAUDE_MODEL,
            "status": "error",
            "error": "ANTHROPIC_API_KEY не задан в .env",
        }

    resolved_model = _resolve_model(model or DEFAULT_CLAUDE_MODEL)

    # Формируем список сообщений
    messages = []
    if conversation_history:
        messages.extend(conversation_history)
    messages.append({"role": "user", "content": question})

    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }

    payload = {
        "model": resolved_model,
        "max_tokens": 4096,
        "system": (
            "Ты — ИИ-ассистент Claude в системе VAllround. "
            "Отвечай на русском языке, если вопрос задан на русском. "
            "Будь точным, кратким и полезным."
        ),
        "messages": messages,
    }

    try:
        async with httpx.AsyncClient(timeout=90.0) as client:
            resp = await client.post(ANTHROPIC_API_URL, json=payload, headers=headers)

            if resp.status_code != 200:
                error_detail = resp.text[:300]
                logger.error(f"[CLAUDE] HTTP {resp.status_code}: {error_detail}")
                return {
                    "text": "",
                    "model": resolved_model,
                    "status": "error",
                    "error": f"Anthropic API HTTP {resp.status_code}: {error_detail}",
                }

            data = resp.json()
            text = data.get("content", [{}])[0].get("text", "")
            logger.info(f"[CLAUDE] Ответ получен ({len(text)} символов), модель: {resolved_model}")
            return {"text": text, "model": resolved_model, "status": "ok"}

    except Exception as e:
        logger.error(f"[CLAUDE] Ошибка запроса: {e}")
        return {"text": "", "model": resolved_model, "status": "error", "error": str(e)}


async def ask_claude_vision(prompt: str, image_bytes: bytes, media_type: str = "image/jpeg", model: str = None) -> dict:
    """
    Запрос к Claude с изображением (Vision) через Anthropic HTTP API.
    """
    api_key = os.getenv("ANTHROPIC_API_KEY", "")
    if not api_key:
        return {
            "text": "",
            "model": model or DEFAULT_CLAUDE_MODEL,
            "status": "error",
            "error": "ANTHROPIC_API_KEY не задан в .env",
        }

    resolved_model = _resolve_model(model or DEFAULT_CLAUDE_MODEL)
    import base64
    b64_data = base64.b64encode(image_bytes).decode("utf-8")

    # Claude requires media_type for images.

    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }

    payload = {
        "model": resolved_model,
        "max_tokens": 4096,
        "system": "Ты — ИИ-ассистент Claude в системе VAllround.",
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": media_type,
                            "data": b64_data,
                        }
                    },
                    {
                        "type": "text",
                        "text": prompt
                    }
                ]
            }
        ],
    }

    try:
        async with httpx.AsyncClient(timeout=90.0) as client:
            resp = await client.post(ANTHROPIC_API_URL, json=payload, headers=headers)

            if resp.status_code != 200:
                error_detail = resp.text[:300]
                logger.error(f"[CLAUDE_VISION] HTTP {resp.status_code}: {error_detail}")
                return {
                    "text": "",
                    "model": resolved_model,
                    "status": "error",
                    "error": f"Anthropic API HTTP {resp.status_code}: {error_detail}",
                }

            data = resp.json()
            text = data.get("content", [{}])[0].get("text", "")
            logger.info(f"[CLAUDE_VISION] Ответ получен ({len(text)} символов), модель: {resolved_model}")
            return {"text": text, "model": resolved_model, "status": "ok"}

    except Exception as e:
        logger.error(f"[CLAUDE_VISION] Ошибка запроса: {e}")
        return {"text": "", "model": resolved_model, "status": "error", "error": str(e)}
