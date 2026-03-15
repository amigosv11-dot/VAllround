"""
Local PDF/Scan Parser for Engineering Documents
Tool: Docling (IBM) | Optimized for RTX 2070 Super 8GB VRAM

Fixes vs original:
- Безопасное получение количества страниц (pages — итератор, не список)
- Нормализация суффикса .tif → .tiff
- Исключение output_dir из рекурсивного обхода (чтобы не парсить свои JSON)
- Логирование доступности CUDA при старте
"""

import os
import json
import logging
from pathlib import Path

try:
    import torch
    CUDA_AVAILABLE = torch.cuda.is_available()
    GPU_NAME = torch.cuda.get_device_name(0) if CUDA_AVAILABLE else "N/A"
except ImportError:
    CUDA_AVAILABLE = False
    GPU_NAME = "PyTorch не установлен"

try:
    from docling.document_converter import DocumentConverter
    DOCLING_AVAILABLE = True
except ImportError:
    DOCLING_AVAILABLE = False

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger("LocalPC_Parser_RTX2070")


class EngineeringDocumentParser:
    def __init__(self, input_dir: str = r"D:\Data", output_dir: str = r"D:\Data\Parsed_Graph_Ready"):
        self.input_dir = Path(input_dir).resolve()
        self.output_dir = Path(output_dir).resolve()
        self.output_dir.mkdir(parents=True, exist_ok=True)

        logger.info(f"CUDA доступна: {CUDA_AVAILABLE} | GPU: {GPU_NAME}")

        if DOCLING_AVAILABLE:
            logger.info("Инициализация Docling DocumentConverter...")
            self.converter = DocumentConverter()
        else:
            logger.warning(
                "Docling не установлен. Запуск в режиме симуляции. "
                "Установите: pip install docling"
            )

    def _get_page_count(self, document) -> int:
        """Безопасно получает количество страниц (pages может быть итератором)."""
        try:
            pages = document.pages
            # Если это список или объект с len()
            return len(pages)
        except TypeError:
            # Если это генератор/итератор — преобразуем
            try:
                return sum(1 for _ in pages)
            except Exception:
                return 0
        except AttributeError:
            return 0

    def parse_file(self, file_path: Path):
        """Парсит один инженерный документ в Graph-Ready JSON формат."""
        logger.info(f"Парсинг: {file_path.name}")

        output_path = self.output_dir / f"{file_path.stem}_graph_ready.json"

        if output_path.exists():
            logger.info(f"Пропуск {file_path.name} — уже обработан.")
            return

        try:
            if DOCLING_AVAILABLE:
                result = self.converter.convert(str(file_path))
                markdown_text = result.document.export_to_markdown()
                page_count = self._get_page_count(result.document)

                graph_ready_data = {
                    "source_file": str(file_path),
                    "file_name": file_path.name,
                    "full_text_markdown": markdown_text,
                    "metadata": {
                        "pages": page_count,
                        "parser": "Docling",
                        "gpu": GPU_NAME if CUDA_AVAILABLE else "CPU"
                    }
                }
            else:
                import time
                time.sleep(0.5)
                graph_ready_data = {
                    "source_file": str(file_path),
                    "file_name": file_path.name,
                    "full_text_markdown": (
                        f"# Симуляция: {file_path.name}\n\n"
                        f"| KKS Code | Description |\n|---|---|\n| 10MBY01 | Pump |"
                    ),
                    "metadata": {
                        "pages": 1,
                        "parser": "Simulated_Fallback",
                        "gpu": "N/A"
                    }
                }

            with open(output_path, 'w', encoding='utf-8') as f:
                json.dump(graph_ready_data, f, indent=4, ensure_ascii=False)

            logger.info(f"Сохранено: {output_path}")

        except Exception as e:
            logger.error(f"Ошибка при парсинге {file_path.name}: {e}")

    def run(self):
        """Рекурсивно сканирует input_dir и парсит все поддерживаемые файлы."""
        logger.info(f"Сканирование директории: {self.input_dir}")

        if not self.input_dir.exists():
            logger.error(f"Директория не существует: {self.input_dir}")
            return

        # FIX: .tif нормализуется до .tiff для единообразия
        supported_extensions = {'.pdf', '.docx', '.pptx', '.jpg', '.jpeg', '.png', '.tiff'}

        for file_path in self.input_dir.rglob('*'):
            if not file_path.is_file():
                continue

            # FIX: Пропускаем output_dir, чтобы не парсить свои же JSON
            try:
                file_path.relative_to(self.output_dir)
                continue  # файл находится внутри output_dir — пропускаем
            except ValueError:
                pass

            # FIX: Нормализуем .tif → .tiff
            suffix = file_path.suffix.lower()
            if suffix == '.tif':
                suffix = '.tiff'

            if suffix in supported_extensions:
                self.parse_file(file_path)

        logger.info("Парсинг завершён.")


if __name__ == "__main__":
    parser = EngineeringDocumentParser(
        input_dir=r"D:\Data",
        output_dir=r"D:\Data\Parsed_Graph_Ready"
    )
    parser.run()
