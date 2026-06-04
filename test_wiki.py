import asyncio
import httpx
import json

async def test():
    async with httpx.AsyncClient(timeout=30.0) as client:
        params = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": "Bangladesh",
            "gsrnamespace": "6",
            "prop": "imageinfo",
            "iiprop": "url"
        }
        headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}
        resp = await client.get("https://commons.wikimedia.org/w/api.php", params=params, headers=headers)
        data = resp.json()
        print(json.dumps(data, indent=2))

asyncio.run(test())
