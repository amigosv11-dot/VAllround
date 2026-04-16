"""
Gemini Flash Vision OCR — обработка PDF/изображений.
Ротация API-ключей round-robin из settings.API_KEYS.
Использует google-genai SDK (НЕ Vertex AI).
"""

import logging
import itertools
from google import genai
from src.config.settings import API_KEYS

logger = logging.getLogger(__name__)

# Фильтруем пустые ключи и создаём бесконечный итератор
_active_keys = [v for v in API_KEYS.values() if v]
_key_cycle = itertools.cycle(_active_keys) if _active_keys else None

# Модель для OCR
VISION_MODEL = "gemini-2.0-flash"


def _get_next_client() -> genai.Client:
    """Получить клиент с очередным API-ключом (round-robin)."""
    if not _key_cycle:
        raise RuntimeError("Нет доступных API-ключей! Проверьте .env")
    key = next(_key_cycle)
    return genai.Client(api_key=key)


async def process_pdf_from_url(pdf_url: str, prompt: str = None) -> dict:
    """
    Обработать PDF по URL через Gemini Vision.
    Возвращает: {"text": ..., "model": ..., "status": "ok"|"error", "error": ...}
    """
    if prompt is None:
        prompt = (
            "Извлеки весь текст из этого документа. "
            "Сохрани структуру: заголовки, списки, таблицы. "
            "Ответ дай в формате Markdown."
        )

    try:
        client = _get_next_client()
        response = client.models.generate_content(
            model=VISION_MODEL,
            contents=[
                {
                    "role": "user",
                    "parts": [
                        {"text": prompt},
                        {"file_data": {"file_uri": pdf_url, "mime_type": "application/pdf"}},
                    ],
                }
            ],
        )
        text = response.text if response.text else ""
        logger.info(f"[VISION] Обработан PDF: {pdf_url[:60]}... ({len(text)} символов)")
        return {"text": text, "model": VISION_MODEL, "status": "ok"}
    except Exception as e:
        logger.error(f"[VISION] Ошибка обработки {pdf_url[:60]}...: {e}")
        return {"text": "", "model": VISION_MODEL, "status": "error", "error": str(e)}


async def process_image_from_bytes(image_bytes: bytes, filename: str = "image.jpg", prompt: str = None) -> dict:
    """
    Обработать изображение из байтов (загруженный файл).
    """
    if prompt is None:
        prompt = "Опиши это изображение в деталях."

    try:
        client = _get_next_client()
        import base64
        b64_data = base64.b64encode(image_bytes).decode("utf-8")

        # Determine mime_type based on common extensions (simplistic approach)
        mime_type = "image/jpeg"
        lower_filename = filename.lower()
        if lower_filename.endswith(".png"):
            mime_type = "image/png"
        elif lower_filename.endswith(".webp"):
            mime_type = "image/webp"

        response = client.models.generate_content(
            model=VISION_MODEL,
            contents=[
                {
                    "role": "user",
                    "parts": [
                        {"text": prompt},
                        {"inline_data": {"mime_type": mime_type, "data": b64_data}},
                    ],
                }
            ],
        )
        text = response.text if response.text else ""
        logger.info(f"[VISION] Обработано изображение '{filename}' ({len(text)} символов)")
        return {"text": text, "model": VISION_MODEL, "status": "ok"}
    except Exception as e:
        logger.error(f"[VISION] Ошибка обработки изображения '{filename}': {e}")
        return {"text": "", "model": VISION_MODEL, "status": "error", "error": str(e)}


async def process_pdf_from_bytes(pdf_bytes: bytes, filename: str = "document.pdf", prompt: str = None) -> dict:
    """
    Обработать PDF из байтов (загруженный файл).
    """
    if prompt is None:
        prompt = (
            "Извлеки весь текст из этого документа. "
            "Сохрани структуру: заголовки, списки, таблицы. "
            "Ответ дай в формате Markdown."
        )

    try:
        client = _get_next_client()
        import base64
        b64_data = base64.b64encode(pdf_bytes).decode("utf-8")

        response = client.models.generate_content(
            model=VISION_MODEL,
            contents=[
                {
                    "role": "user",
                    "parts": [
                        {"text": prompt},
                        {"inline_data": {"mime_type": "application/pdf", "data": b64_data}},
                    ],
                }
            ],
        )
        text = response.text if response.text else ""
        logger.info(f"[VISION] Обработан PDF '{filename}' ({len(text)} символов)")
        return {"text": text, "model": VISION_MODEL, "status": "ok"}
    except Exception as e:
        logger.error(f"[VISION] Ошибка обработки '{filename}': {e}")
        return {"text": "", "model": VISION_MODEL, "status": "error", "error": str(e)}


async def ask_gemini(question: str, model: str = None) -> dict:
    """
    Простой текстовый запрос к Gemini (для чата).
    """
    model = model or VISION_MODEL
    try:
        client = _get_next_client()
        response = client.models.generate_content(
            model=model,
            contents=question,
        )
        text = response.text if response.text else ""
        return {"text": text, "model": model, "status": "ok"}
    except Exception as e:
        logger.error(f"[VISION] Ошибка запроса Gemini: {e}")
        return {"text": "", "model": model, "status": "error", "error": str(e)}
