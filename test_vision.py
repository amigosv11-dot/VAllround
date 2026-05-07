import asyncio
from src.worker.vision import process_pdf_from_bytes

async def main():
    print("Test vision")

if __name__ == "__main__":
    asyncio.run(main())
