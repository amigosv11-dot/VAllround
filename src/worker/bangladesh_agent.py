"""
Bangladesh Agent - Fetches images of Bangladesh from Wikimedia Commons and describes them for realistic scene staging.
"""

import logging
import httpx
from src.worker.vision import process_image_from_bytes

logger = logging.getLogger(__name__)

async def fetch_bangladesh_images(limit: int = 3) -> list[dict]:
    """
    Fetches image URLs of Bangladesh from Wikimedia Commons API.
    """
    url = "https://en.wikipedia.org/w/api.php"
    params = {
        "action": "query",
        "format": "json",
        "prop": "imageinfo",
        "generator": "search",
        "gsrsearch": "Bangladesh street scene OR Bangladesh landscape OR Bangladesh daily life",
        "gsrnamespace": "6", # File namespace
        "gsrlimit": str(limit),
        "iiprop": "url"
    }

    images = []
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()

            pages = data.get("query", {}).get("pages", {})
            for page_id, page_info in pages.items():
                imageinfo = page_info.get("imageinfo", [])
                if imageinfo:
                    img_url = imageinfo[0].get("url")
                    title = page_info.get("title")
                    if img_url:
                        images.append({"title": title, "url": img_url})
    except Exception as e:
        logger.error(f"[BANGLADESH_AGENT] Error fetching images: {e}")

    return images

async def analyze_bangladesh_images(limit: int = 3) -> list[dict]:
    """
    Fetches images and uses Gemini to describe them in detail.
    """
    images = await fetch_bangladesh_images(limit)
    results = []

    prompt = (
        "Ты — эксперт по локациям и постановке сцен (location scout/set designer). "
        "Опиши это фото из Бангладеш в мельчайших деталях для максимально реалистичного воссоздания сцены. "
        "Опиши освещение, текстуры, материалы, окружающие объекты, погоду, атмосферу, "
        "позы людей (если есть), архитектурные особенности и любые мелкие детали, которые делают сцену аутентичной."
    )

    async with httpx.AsyncClient(timeout=30.0) as client:
        for img in images:
            try:
                resp = await client.get(img["url"])
                resp.raise_for_status()
                image_bytes = resp.content

                analysis = await process_image_from_bytes(
                    image_bytes=image_bytes,
                    filename=img["title"],
                    prompt=prompt
                )

                results.append({
                    "title": img["title"],
                    "url": img["url"],
                    "description": analysis.get("text", ""),
                    "status": analysis.get("status", "error")
                })
            except Exception as e:
                logger.error(f"[BANGLADESH_AGENT] Error analyzing {img['title']}: {e}")
                results.append({
                    "title": img["title"],
                    "url": img["url"],
                    "description": "",
                    "status": "error",
                    "error": str(e)
                })

    return results
