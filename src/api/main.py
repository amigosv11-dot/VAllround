"""
VAllround REST API v3.0
Запуск: uvicorn src.api.main:app --host 0.0.0.0 --port 8000
"""

from fastapi import FastAPI, Depends, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from src.core.vpn_mesh import check_full_mesh
from src.api.routes import tasks, history, chat, graph, models
import os

API_KEY = os.getenv("VALLROUND_API_KEY", "vallround-api-key-2026")


async def verify_api_key(x_api_key: str = Header(None)):
    if x_api_key != API_KEY:
        raise HTTPException(status_code=401, detail="Invalid API key (VPN Auth Required)")


app = FastAPI(title="VAllround API", description="Управленческий центр VAllround v3")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# === Подключаем роуты ===
app.include_router(tasks.router, dependencies=[Depends(verify_api_key)])
app.include_router(history.router, dependencies=[Depends(verify_api_key)])
app.include_router(chat.router, dependencies=[Depends(verify_api_key)])
app.include_router(graph.router, dependencies=[Depends(verify_api_key)])
app.include_router(models.router, dependencies=[Depends(verify_api_key)])


# === Базовые эндпоинты ===
@app.get("/api/health")
async def health():
    return {"status": "ok", "service": "api", "version": "3.0"}


@app.get("/api/vms", dependencies=[Depends(verify_api_key)])
async def get_vms():
    return await check_full_mesh()


@app.get("/api/dashboard", dependencies=[Depends(verify_api_key)])
async def get_dashboard():
    """Сводка системы для дашборда."""
    mesh = await check_full_mesh()

    # Счётчики из mesh
    online = sum(1 for v in mesh.values() if v["ping"])
    total = len(mesh)

    return {
        "vms": mesh,
        "summary": {
            "online": online,
            "total": total,
        },
        "version": "3.0",
    }


# === Раздача статики дашборда ===
dashboard_dir = Path(__file__).parent.parent / "dashboard"
if dashboard_dir.exists():
    app.mount("/", StaticFiles(directory=str(dashboard_dir), html=True), name="dashboard")
