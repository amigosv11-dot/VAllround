"""
VAllround Labs | Controlled Vertex AI Parser v1.0 (Deep Quality Test Run)
-------------------------------------------------------------------------
Стратегия:
1. Контролируемый прогон ~5000 документов для оценки качества и стоимости.
2. Используем ТОЛЬКО Gemini 1.5 Pro через Vertex AI для сжигания кредитов.
3. Скорость искусственно занижена для наблюдения за процессом.
4. Жесткая валидация KKS и графовая структура на выходе.
"""

import os
import re
import json
import time
import logging
from pathlib import Path
from typing import List, Optional, Literal
from queue import Queue, Empty
from threading import Thread

import vertexai
from vertexai.generative_models import GenerativeModel, Part
from pydantic import BaseModel, Field, validator, ValidationError
from dotenv import load_dotenv

# --- 1. КОНФИГУРАЦИЯ ---
load_dotenv(Path(__file__).parent.parent / ".env")

PROJECT_ID = os.getenv("PROJECT_ID", "vallround")
LOCATION = "us-central1"

MODEL_PRO = "gemini-1.5-pro-002"

INPUT_DIR = Path("C:/Users/Владимир/Desktop/VAllround_Shared/00_INPUT_DOCS_TEST_5K")
OUTPUT_DIR = Path("C:/Users/Владимир/Desktop/VAllround_Shared/02_RESULTS_PRO_CONTROLLED")
LOG_FILE = Path("controlled_run.log")

# --- Контроль скорости и объема ---
WORKER_THREADS = 2
DELAY_PER_TASK_SEC = 20  # Задержка после каждой задачи для снижения RPM
MAX_FILES_TO_PROCESS = 5000


def setup_logging():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=[
            logging.FileHandler(LOG_FILE, encoding='utf-8'),
            logging.StreamHandler()
        ]
    )
    return logging.getLogger("ControlledRun")

log = setup_logging()

# --- 2. ЛОГИКА ВАЛИДАЦИИ KKS ---
def clean_kks_string(kks: str) -> str:
    if not kks:
        return ""
    clean = kks.upper().strip().replace(" ", "")
    clean = clean.replace("O", "0").replace("I", "1").replace("З", "3")
    clean = re.sub(r'[А-Яа-я]', '', clean)
    return clean

# --- 3. СТРУКТУРЫ ДАННЫХ (PYDANTIC) ---
class GraphNode(BaseModel):
    id: str = Field(..., description="Уникальный ID сущности (KKS код или название)")
    type: str = Field(..., description="Тип: Equipment, System, Document, Signal")
    description: Optional[str] = Field(None, description="Описание на русском")

    @validator('id', pre=True, always=True)
    def validate_id(cls, v, values):
        if values.get('type') in ['Equipment', 'Signal', 'System']:
            return clean_kks_string(v)
        return v

class GraphEdge(BaseModel):
    source: str = Field(..., description="ID источника")
    target: str = Field(..., description="ID цели")
    relation: str = Field(..., description="Тип связи: CONNECTED_TO, PART_OF, CONTROLS")

    @validator('source', 'target', pre=True, always=True)
    def validate_refs(cls, v):
        return clean_kks_string(v)

class DocumentAnalysis(BaseModel):
    full_text: str = Field(..., description="Весь распознанный текст")
    doc_type: Literal["Text", "Drawing", "Table", "Mixed"]
    nodes: List[GraphNode] = Field(default_factory=list)
    edges: List[GraphEdge] = Field(default_factory=list)
    confidence: float = Field(..., description="Уверенность (0.0-1.0)")
    processing_model: str = Field(default=MODEL_PRO)

# --- 4. КЛАСС ПАРСЕРА ---
class VertexParser:
    def __init__(self):
        try:
            vertexai.init(project=PROJECT_ID, location=LOCATION)
            log.info(f"✅ Vertex AI инициализирован для проекта: {PROJECT_ID}")
        except Exception as e:
            log.critical(f"❌ Ошибка инициализации Vertex AI: {e}")
            log.warning("👉 Убедись, что выполнен вход: gcloud auth application-default login")
            exit(1)
        self.model = GenerativeModel(MODEL_PRO)

    def process_file(self, file_path: Path) -> Optional[DocumentAnalysis]:
        try:
            with open(file_path, "rb") as f:
                file_data = f.read()
            pdf_part = Part.from_data(data=file_data, mime_type="application/pdf")
        except Exception as e:
            log.error(f"Ошибка чтения файла {file_path.name}: {e}")
            return None

        prompt_text = """
        Ты - эксперт по документации АЭС. Твоя задача - извлечь структуру для Графа Знаний.
        
        ИНСТРУКЦИЯ:
        1. Прочитай документ (текст и чертежи).
        2. Найди все KKS коды. Помни: в KKS нет букв 'O' и 'I', это цифры '0' и '1'. Исправляй это.
        3. Составь список Узлов (Nodes): Оборудование, Системы.
        4. Составь список Связей (Edges): Как оборудование соединено (трубы, кабели).
        5. Оцени свою уверенность (confidence).
        
        Верни ТОЛЬКО JSON в соответствии со схемой.
        """

        generation_config = {
            "max_output_tokens": 8192,
            "temperature": 0.1,
            "response_mime_type": "application/json",
        }

        try:
            responses = self.model.generate_content(
                [prompt_text, pdf_part],
                generation_config=generation_config,
                stream=False
            )
            
            raw_text = responses.text
            
            try:
                cleaned_json = raw_text.strip().removeprefix("```json").removesuffix("```")
                data = DocumentAnalysis.parse_raw(cleaned_json)
                data.processing_model = MODEL_PRO
                return data
            except ValidationError as ve:
                log.error(f"❌ Ошибка валидации Pydantic для {file_path.name}: {ve}")
                return None
                
        except Exception as e:
            log.error(f"❌ Ошибка вызова Vertex AI для {file_path.name}: {e}")
            return None

# --- 5. ВОРКЕР ---
def worker(q: Queue, parser: VertexParser):
    while True:
        try:
            file_path = q.get_nowait()
        except Empty:
            break
            
        log.info(f"⚙️ Взят в работу: {file_path.name}")
        try:
            result = parser.process_file(file_path)
            
            if result:
                out_path = OUTPUT_DIR / f"{file_path.stem}.json"
                with open(out_path, "w", encoding="utf-8") as f:
                    f.write(result.json(indent=2, ensure_ascii=False))
                log.info(f"✅ Сохранено: {out_path.name} | Уверенность: {result.confidence:.2f}")
            else:
                log.error(f"💀 Файл не обработан: {file_path.name}")
                
        except Exception as e:
            log.critical(f"Критическая ошибка воркера для {file_path.name}: {e}")
        finally:
            q.task_done()
            log.info(f"💤 Пауза {DELAY_PER_TASK_SEC} сек...")
            time.sleep(DELAY_PER_TASK_SEC)

# --- 6. ТОЧКА ВХОДА ---
def main():
    INPUT_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    
    parser = VertexParser()
    
    q = Queue()
    all_files = list(INPUT_DIR.glob("*.pdf"))
    
    if not all_files:
        log.warning(f"Папка для тестового прогона пуста: {INPUT_DIR}")
        return
        
    files_to_process = []
    for f in all_files:
        if not (OUTPUT_DIR / f"{f.stem}.json").exists():
            files_to_process.append(f)
        if len(files_to_process) >= MAX_FILES_TO_PROCESS:
            break
            
    if not files_to_process:
        log.info("🎉 Все файлы из тестовой выборки уже обработаны.")
        return

    for f in files_to_process:
        q.put(f)
        
    log.info(f"🚀 Запуск контролируемого прогона!")
    log.info(f"Файлов в очереди: {q.qsize()}")
    log.info(f"Потоков: {WORKER_THREADS}")
    log.info(f"Задержка: {DELAY_PER_TASK_SEC} сек/задачу")
    
    threads = []
    for _ in range(WORKER_THREADS):
        t = Thread(target=worker, args=(q, parser))
        t.start()
        threads.append(t)
        
    # Мониторинг очереди в основном потоке
    total_tasks = q.qsize()
    while not q.empty():
        remaining = q.qsize()
        progress = (total_tasks - remaining) / total_tasks * 100
        log.info(f"📊 Прогресс: {progress:.1f}% ({total_tasks - remaining}/{total_tasks})")
        time.sleep(60) # Обновление прогресса раз в минуту
        
    for t in threads:
        t.join()
        
    log.info("🏁 Тестовый прогон завершен.")

if __name__ == "__main__":
    main()
