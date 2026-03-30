"""
Ollama Worker — работа с локальными моделями (Qwen2-VL, Moondream2 и др.).
"""

import logging
import httpx
import base64

logger = logging.getLogger(__name__)

OLLAMA_URL = "http://localhost:11434/api"

async def ask_ollama(question: str, model: str, images: list = None) -> dict:
    """
    Запрос к локальной модели через Ollama.
    images: список байтов изображений.
    """
    try:
        payload = {
            "model": model,
            "prompt": question,
            "stream": False,
        }
        
        if images:
            # Для Qwen2-VL и Moondream кодируем в base64
            payload["images"] = [base64.b64encode(img).decode("utf-8") for img in images]

        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(f"{OLLAMA_URL}/generate", json=payload)
            if resp.status_code != 200:
                return {"text": "", "model": model, "status": "error", "error": f"Ollama HTTP {resp.status_code}"}
            
            data = resp.json()
            return {"text": data.get("response", ""), "model": model, "status": "ok"}
            
    except Exception as e:
        logger.error(f"[OLLAMA] Ошибка запроса: {e}")
        return {"text": "", "model": model, "status": "error", "error": str(e)}
