import asyncio
import aiohttp
from src.config.settings import VPN_DEVICES, HEALTH_PORT

async def ping_peer(ip: str, timeout: int = 3) -> bool:
    try:
        proc = await asyncio.create_subprocess_exec(
            "ping", "-c", "1", "-W", str(timeout), ip,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL
        )
        await proc.wait()
        return proc.returncode == 0
    except Exception:
        return False

async def check_health(ip: str) -> dict | None:
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(f"http://{ip}:{HEALTH_PORT}/health", timeout=aiohttp.ClientTimeout(total=5)) as r:
                return await r.json() if r.status == 200 else None
    except Exception:
        return None

async def check_full_mesh() -> dict:
    results = {}
    for name, dev in VPN_DEVICES.items():
        ip = dev["ip"]
        ping_ok = await ping_peer(ip)
        health = await check_health(ip) if (ping_ok and dev["ports"]) else None
        results[name] = {"ip": ip, "role": dev["role"], "ping": ping_ok, "health": health}
    return results

async def get_mesh_status_text() -> str:
    mesh = await check_full_mesh()
    lines = ["🔒 **VPN Mesh (5 устройств):**"]
    for name, info in mesh.items():
        if info["health"]:
            emoji = "🟢"
            detail = f"{info['health'].get('role','?')} | uptime {info['health'].get('uptime_seconds',0)//60}м"
        elif info["ping"]:
            emoji = "🟡"
            detail = "ping OK (нет health-сервера)"
        else:
            emoji = "🔴"
            detail = "НЕДОСТУПЕН"
        lines.append(f"  {emoji} **{name}** ({info['ip']}) — {detail}")
    return "\n".join(lines)
