import asyncio
import httpx

async def main():
    async with httpx.AsyncClient() as client:
        params = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": "Bangladesh high quality",
            "gsrnamespace": "6",
            "prop": "imageinfo",
            "iiprop": "url",
            "gsroffset": 0
        }
        headers = {"User-Agent": "VAllroundBot/1.0 (contact@vallround.com)"}
        resp = await client.get("https://commons.wikimedia.org/w/api.php", params=params, headers=headers)
        data = resp.json()
        print(data)

asyncio.run(main())
