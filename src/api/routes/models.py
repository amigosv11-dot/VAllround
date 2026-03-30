"""
Роуты для управления моделями Ollama.
"""

from fastapi import APIRouter, HTTPException, BackgroundTasks
from pydantic import BaseModel
from typing import List, Optional
import httpx
import logging

router = APIRouter(prefix="/api/models", tags=["models"])
logger = logging.getLogger(__name__)

OLLAMA_URL = "http://localhost:11434/api"

class ModelInfo(BaseModel):
    name: str
    size: Optional[int] = None
    modified_at: Optional[str] = None
    parameter_size: Optional[str] = None

class PullRequest(BaseModel):
    name: str

@router.get("", response_model=List[ModelInfo])
async def list_models():
    """Список установленных моделей Ollama."""
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(f"{OLLAMA_URL}/tags")
            if resp.status_code != 200:
                logger.error(f"Ollama error: {resp.status_code}")
                return []
            
            data = resp.json()
            models = []
            for m in data.get("models", []):
                models.append(ModelInfo(
                    name=m.get("name"),
                    size=m.get("size"),
                    modified_at=m.get("modified_at"),
                    parameter_size=m.get("details", {}).get("parameter_size")
                ))
            return models
    except Exception as e:
        logger.error(f"Failed to connect to Ollama: {e}")
        return []

async def _pull_model_bg(name: str):
    """Фоновая задача для загрузки модели без таймаута."""
    try:
        async with httpx.AsyncClient(timeout=None) as client:
            resp = await client.post(f"{OLLAMA_URL}/pull", json={"name": name, "stream": False})
            if resp.status_code != 200:
                logger.error(f"Ollama error pulling {name}: {resp.status_code} - {resp.text}")
            else:
                logger.info(f"Ollama pull {name} finished successfully.")
    except Exception as e:
        logger.error(f"Exception while pulling {name} in bg: {e}")

@router.post("/pull")
async def pull_model(req: PullRequest, background_tasks: BackgroundTasks):
    """Скачать новую модель."""
    # Запускаем в фоне, чтобы долгое скачивание не отключало и не вешало сервер (issue с таймаутом)
    background_tasks.add_task(_pull_model_bg, req.name)
    return {"status": "started", "model": req.name}

@router.delete("/{name}")
async def delete_model(name: str, confirmation: str):
    """Удалить модель (требуется подтверждение 'удалить')."""
    if confirmation != "удалить":
        raise HTTPException(status_code=400, detail="Неверное подтверждение")
    
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.request("DELETE", f"{OLLAMA_URL}/delete", json={"name": name})
            if resp.status_code != 200:
                 raise HTTPException(status_code=resp.status_code, detail="Ошибка Ollama при удалении")
            return {"status": "deleted", "model": name}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/search")
async def search_models(q: str):
    """Заглушка для поиска (в реальности Ollama не имеет поиска, 
    обычно ищут на ollama.com/library). Здесь мы просто 
    предложим несколько популярных."""
    popular = ["llama3:8b", "phi3:mini", "mistral", "qwen2-vl:2b", "moondream:1.8b"]
    results = [m for m in popular if q.lower() in m.lower()]
    return {"results": results}
