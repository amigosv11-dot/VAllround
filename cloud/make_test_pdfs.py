import fitz

def create_text_pdf(path):
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((50, 50), "Это тестовый текстовый PDF документ для парсера.")
    doc.save(path)
    doc.close()

def create_scan_pdf(path):
    # Создаем PDF без текста, просто пустую страницу (имитация скана/картинки без OCR)
    doc = fitz.open()
    page = doc.new_page()
    # Просто нарисуем прямоугольник
    page.draw_rect(fitz.Rect(50, 50, 200, 200), fill=(0, 0, 0))
    doc.save(path)
    doc.close()

import os
os.makedirs("C:/tmp/test_archive", exist_ok=True)
create_text_pdf("C:/tmp/test_archive/test_text.pdf")
create_scan_pdf("C:/tmp/test_archive/test_scan.pdf")
print("Тестовые файлы созданы.")
