"""
LocalGPT Worker — совместимый с OpenAI API локальный сервер (localhost:3000).
Работает с LM Studio, Jan.ai, LocalAI, text-generation-webui и др.
Эндпоинт: POST /v1/chat/completions
"""

import logging
import os
import httpx

logger = logging.getLogger(__name__)

# Адрес локального GPT-сервера
LOCAL_GPT_URL = os.getenv("LOCAL_GPT_URL", "http://localhost:3000")
LOCAL_GPT_ENDPOINT = f"{LOCAL_GPT_URL}/v1/chat/completions"

# Модель по умолчанию (зависит от того, что запущено на сервере)
DEFAULT_LOCAL_MODEL = os.getenv("LOCAL_GPT_MODEL", "gpt-4")


async def ask_local_gpt(question: str, model: str = None, conversation_history: list = None) -> dict:
    """
    Запрос к локальному GPT-совместимому серверу (OpenAI format).
    
    JSON-запрос:
    {
        "model": "gpt-4",
        "messages": [
            {"role": "system", "content": "..."},
            {"role": "user", "content": "твой вопрос"}
        ],
        "max_tokens": 4096,
        "temperature": 0.7,
        "stream": false
    }
    
    JSON-ответ:
    {
        "choices": [
            {"message": {"content": "ответ модели"}}
        ],
        "model": "gpt-4",
        "usage": {...}
    }
    """
    resolved_model = model or DEFAULT_LOCAL_MODEL

    # Формируем историю сообщений
    messages = [
        {
            "role": "system",
            "content": (
                "Ты — ИИ-ассистент в системе VAllround. "
                "Отвечай на русском языке, если вопрос задан на русском. "
                "Будь точным, кратким и полезным."
            ),
        }
    ]

    if conversation_history:
        messages.extend(conversation_history)

    messages.append({"role": "user", "content": question})

    payload = {
        "model": resolved_model,
        "messages": messages,
        "max_tokens": 4096,
        "temperature": 0.7,
        "stream": False,
    }

    headers = {
        "Content-Type": "application/json",
        # Некоторые серверы требуют ключ — если нет, пустая строка не мешает
        "Authorization": f"Bearer {os.getenv('LOCAL_GPT_API_KEY', 'local')}",
    }

    try:
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(LOCAL_GPT_ENDPOINT, json=payload, headers=headers)

            if resp.status_code != 200:
                error_detail = resp.text[:300]
                logger.error(f"[LOCAL_GPT] HTTP {resp.status_code}: {error_detail}")
                return {
                    "text": "",
                    "model": resolved_model,
                    "status": "error",
                    "error": f"LocalGPT HTTP {resp.status_code}: {error_detail}",
                }

            data = resp.json()
            choices = data.get("choices", [])
            if not choices:
                return {"text": "", "model": resolved_model, "status": "error", "error": "Пустой ответ от сервера"}

            text = choices[0].get("message", {}).get("content", "")
            actual_model = data.get("model", resolved_model)
            logger.info(f"[LOCAL_GPT] Ответ получен ({len(text)} символов), модель: {actual_model}")
            return {"text": text, "model": actual_model, "status": "ok"}

    except httpx.ConnectError:
        logger.error(f"[LOCAL_GPT] Нет соединения с {LOCAL_GPT_URL}")
        return {
            "text": "",
            "model": resolved_model,
            "status": "error",
            "error": f"Нет соединения с LocalGPT ({LOCAL_GPT_URL}). Сервер запущен?",
        }
    except Exception as e:
        logger.error(f"[LOCAL_GPT] Ошибка запроса: {e}")
        return {"text": "", "model": resolved_model, "status": "error", "error": str(e)}
