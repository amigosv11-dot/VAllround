#!/usr/bin/env python3
"""
prepare_true_batch.py — VAllround Batch Master (v3.1)
=====================================================
На основе C.py (коллективная доработка) + финальные правки:
  - doc_label: .S00 = SPEC, остальное = DRAW
  - Команды check / collect / list
  - Привязка к конкретному проекту GCP (для $5 купона)
"""

import os
import sys
import json
import time
import re
import base64
import argparse
import logging
from pathlib import Path
from datetime import datetime
from collections import defaultdict

# ══════════════════════════════════════════════════════
# НАСТРОЙКИ
# ══════════════════════════════════════════════════════
SCRIPT_DIR = Path(__file__).parent.resolve()

try:
    from dotenv import load_dotenv
    env_path = SCRIPT_DIR / ".env"
    if env_path.exists():
        load_dotenv(env_path)
except ImportError:
    pass

REGISTRY_FILE = SCRIPT_DIR / "batch_registry.json"
MODEL = "gemini-3-flash-preview"
API_KEY = os.getenv("GEMINI_API_KEY", "")

MAX_INLINE_PDF_MB = 5
MAX_KOMPLEKT_MB = 50
MAX_POLL_HOURS = 24

PRICE_IN_1M  = 0.0375
PRICE_OUT_1M = 0.150

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(SCRIPT_DIR / "batch_v3.log", encoding="utf-8")
    ]
)
log = logging.getLogger("v3_batch")

# ══════════════════════════════════════════════════════
# ПРОМПТ
# ══════════════════════════════════════════════════════

PROMPT_DRAWING_CROSS = """Ты — эксперт по анализу технических чертежей АЭС для ГРАФОВОЙ БАЗЫ ДАННЫХ.
Задача — извлечь топологию оборудования с чертежа И СВЕРИТЬ его с данными из спецификации этого же комплекта.

ФОРМАТЫ KKS: 10LBA10AA001, 00ACL02GA001N-В01.

Тебе даны файлы ОДНОГО КОМПЛЕКТА (спецификация + чертежи).
Каждый файл помечен меткой: [SPEC] — спецификация, [DRAW] — чертёж.
Ты ДОЛЖЕН:
1. Извлечь ВСЁ оборудование из каждого документа.
2. Сверить: что нашёл на чертеже из спецификации, а что нет.
3. Вернуть СТРОГО JSON:
{
  "metadata": {"doc_number": "...", "type": "комплект"},
  "cross_verification": {
    "matched": [{"kks": "...", "name": "...", "in_spec": true, "in_drawing": true}],
    "only_in_spec": [{"kks": "...", "name": "..."}],
    "only_in_drawing": [{"kks": "...", "name": "..."}]
  },
  "notes": ["все примечания про монтаж, ЗИП, кол-во"]
}"""

# ══════════════════════════════════════════════════════
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# ══════════════════════════════════════════════════════

def load_registry() -> dict:
    if REGISTRY_FILE.exists():
        try:
            with open(REGISTRY_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            log.warning(f"Не удалось прочитать реестр: {e}")
    return {"batches": []}

def save_registry(data: dict):
    with open(REGISTRY_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

def update_registry_status(batch_name: str, new_status: str):
    reg = load_registry()
    for b in reg["batches"]:
        if b["batch_name"] == batch_name:
            b["status"] = new_status
            break
    save_registry(reg)

def get_komplekts(data_dir: Path) -> dict:
    komplekts = defaultdict(list)
    for pdf in sorted(data_dir.rglob("*.pdf")):
        rel = pdf.relative_to(data_dir)
        k_name = rel.parts[0] if len(rel.parts) > 1 else "_ROOT_"
        komplekts[k_name].append(pdf)
    return komplekts

def doc_label(filename: str) -> str:
    """
    Определяет тип документа по имени файла:
      .S00* в имени (например .S0001=C02) → [SPEC] (спецификация)
      Всё остальное → [DRAW] (чертёж)
    """
    if re.search(r'\.S\d{2,}', filename):
        return "[SPEC]"
    return "[DRAW]"

def safe_json_parse(text: str):
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    match = re.search(r'\{.*\}', text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group())
        except json.JSONDecodeError:
            pass
    return None

# ══════════════════════════════════════════════════════
# КОМАНДЫ
# ══════════════════════════════════════════════════════

def cmd_prepare(args):
    data_dir    = Path(args.data_dir)
    results_dir = Path(args.results_dir)

    komplekts = get_komplekts(data_dir)
    log.info(f"🔍 Найдено {len(komplekts)} комплектов в {data_dir}")

    total_files = 0
    total_bytes = 0
    done = {f.stem for f in results_dir.glob("*.json")} if results_dir.exists() else set()

    for name, files in komplekts.items():
        k_bytes = sum(f.stat().st_size for f in files)
        k_mb    = k_bytes / (1024 * 1024)
        total_files += len(files)
        total_bytes += k_bytes
        status = "✅ DONE" if name in done else "📋 PENDING"
        warn   = "  ⚠️  БОЛЬШОЙ" if k_mb > MAX_KOMPLEKT_MB else ""
        print(f"[{status}] {name:40} | {len(files):2} docs | {k_mb:6.2f} MB{warn}")
        for f in files:
            label = doc_label(f.name)
            fmb = f.stat().st_size / (1024*1024)
            print(f"           {label:6} └─ {f.name} ({fmb:.1f} MB)")

    total_mb   = total_bytes / (1024 * 1024)
    est_tokens = total_bytes / 4
    est_cost   = (est_tokens / 1_000_000) * (PRICE_IN_1M + PRICE_OUT_1M)

    print("-" * 80)
    print(f"ИТОГО: {len(komplekts)} комплектов | {total_files} файлов | {total_mb:.1f} MB")
    print(f"Оценка: ~{int(est_tokens):,} токенов → ~${est_cost:.4f} (из ваших $5.00)")
    print(f"Ключ:  ...{API_KEY[-6:]}" if API_KEY else "Ключ:  ❌ НЕ НАЙДЕН")
    print("-" * 80)


def cmd_submit(args):
    from google import genai
    from google.genai import types

    if not API_KEY:
        log.error("❌ Нет ключа GEMINI_API_KEY")
        return

    data_dir    = Path(args.data_dir)
    results_dir = Path(args.results_dir)
    results_dir.mkdir(parents=True, exist_ok=True)

    client = genai.Client(api_key=API_KEY)
    reg    = load_registry()

    # 1. Подхватываем активный батч
    active = [b for b in reg["batches"]
              if b["status"] in ("SUBMITTED", "JOB_STATE_RUNNING", "JOB_STATE_PENDING")]
    if active:
        log.info(f"🔄 Найден активный батч {active[0]['batch_name']}. Переходим к polling...")
        poll_and_collect(client, active[0], results_dir)
        return

    # 2. Отбираем необработанные комплекты
    komplekts  = get_komplekts(data_dir)
    done       = {f.stem for f in results_dir.glob("*.json")}
    to_process = {k: v for k, v in komplekts.items() if k not in done}

    if not to_process:
        log.info("🎉 Все комплекты уже обработаны!")
        return

    for k_name, files in to_process.items():
        k_mb = sum(f.stat().st_size for f in files) / (1024 * 1024)
        if k_mb > MAX_KOMPLEKT_MB:
            log.warning(f"⚠️ Комплект '{k_name}' весит {k_mb:.1f} МБ > {MAX_KOMPLEKT_MB} МБ")

    # 3. Формируем JSONL
    jsonl_path = SCRIPT_DIR / "temp_batch.jsonl"
    uploaded_file_names = []

    log.info(f"📝 Формируем JSONL для {len(to_process)} комплектов...")

    try:
        with open(jsonl_path, "w", encoding="utf-8") as f:
            for k_name, files in to_process.items():
                parts = []
                for pdf in files:
                    label   = doc_label(pdf.name)
                    size_mb = pdf.stat().st_size / (1024 * 1024)

                    if size_mb >= MAX_INLINE_PDF_MB:
                        log.info(f"   📤 File API: {pdf.name} ({size_mb:.1f} МБ)...")
                        try:
                            up = client.files.upload(
                                file=str(pdf),
                                config=types.UploadFileConfig(mime_type="application/pdf")
                            )
                            parts.append({
                                "file_data": {
                                    "mime_type": "application/pdf",
                                    "file_uri": up.uri
                                }
                            })
                            uploaded_file_names.append(up.name)
                        except Exception as e:
                            log.error(f"   ❌ Ошибка загрузки {pdf.name}: {e}. Пропускаем.")
                            continue
                    else:
                        b64 = base64.b64encode(pdf.read_bytes()).decode("utf-8")
                        parts.append({
                            "inline_data": {
                                "mime_type": "application/pdf",
                                "data": b64
                            }
                        })

                    parts.append({"text": f"{label} Filename: {pdf.name}"})

                parts.append({"text": PROMPT_DRAWING_CROSS})

                req = {
                    "custom_id": k_name,
                    "request": {
                        "contents": [{"parts": parts}],
                        "generationConfig": {
                            "responseMimeType": "application/json",
                            "temperature": 0.1
                        }
                    }
                }
                f.write(json.dumps(req, ensure_ascii=False) + "\n")

        # 4. Загружаем JSONL
        log.info("📤 Загружаем JSONL в File API...")
        try:
            uploaded_jsonl = client.files.upload(
                file=str(jsonl_path),
                config=types.UploadFileConfig(mime_type="application/jsonl")
            )
        except Exception as e:
            log.error(f"❌ Ошибка загрузки JSONL: {e}")
            return

        # 5. Создаём Batch
        log.info(f"🚀 Создаём Batch Job ({MODEL})...")
        try:
            batch_job = client.batches.create(
                model=MODEL,
                src=uploaded_jsonl.name,
                config={"display_name": f"v3_batch_{int(time.time())}"}
            )
        except Exception as e:
            log.error(f"❌ Ошибка создания batch: {e}")
            return

        new_entry = {
            "batch_name":     batch_job.name,
            "status":         "SUBMITTED",
            "keys":           list(to_process.keys()),
            "created_at":     datetime.now().isoformat(),
            "uploaded_files": uploaded_file_names
        }
        reg["batches"].append(new_entry)
        save_registry(reg)
        log.info(f"✅ Батч создан! ID: {batch_job.name}")

    finally:
        if jsonl_path.exists():
            try:
                os.remove(jsonl_path)
            except Exception:
                pass

    # 6. Polling
    poll_and_collect(client, new_entry, results_dir)


def poll_and_collect(client, entry: dict, results_dir: Path):
    log.info(f"⏳ Ожидание батча {entry['batch_name']}...")
    finished_states = {
        "JOB_STATE_SUCCEEDED", "JOB_STATE_FAILED",
        "JOB_STATE_CANCELLED", "JOB_STATE_EXPIRED"
    }

    start_time  = time.time()
    max_seconds = MAX_POLL_HOURS * 3600

    while True:
        if time.time() - start_time > max_seconds:
            log.error(f"❌ Таймаут polling ({MAX_POLL_HOURS}ч).")
            update_registry_status(entry["batch_name"], "TIMEOUT")
            break

        try:
            job   = client.batches.get(name=entry["batch_name"])
            state = job.state.name

            if entry.get("status") != state:
                entry["status"] = state
                update_registry_status(entry["batch_name"], state)

            if state in finished_states:
                log.info(f"🏁 Финальный статус: {state}")
                if state == "JOB_STATE_SUCCEEDED":
                    download_results(client, job, entry, results_dir)
                else:
                    log.error(f"❌ Батч завершился: {getattr(job, 'error', state)}")
                break

            stats = getattr(job, "batch_stats", None)
            if stats:
                ok    = getattr(stats, "success_request_count", 0)
                total = getattr(stats, "total_request_count", 0)
                elapsed = int(time.time() - start_time)
                log.info(f"   📊 [{elapsed}с] Прогресс: {ok}/{total}")

            time.sleep(30)

        except KeyboardInterrupt:
            log.info("👋 Polling прерван. Запустите 'submit' снова — батч будет подхвачен.")
            sys.exit(0)
        except Exception as e:
            log.warning(f"⚠️ Ошибка связи: {e}. Повтор через 10с...")
            time.sleep(10)


def download_results(client, job, entry: dict, results_dir: Path):
    log.info("📥 Скачивание результатов...")

    if not (job.dest and getattr(job.dest, "file_name", None)):
        log.error("❌ В ответе нет файла результатов!")
        return

    try:
        content = client.files.download(file=job.dest.file_name)
    except Exception as e:
        log.error(f"❌ Ошибка скачивания: {e}")
        return

    lines = content.decode("utf-8").strip().split("\n")
    count = 0

    for i, line in enumerate(lines):
        line = line.strip()
        if not line:
            continue

        try:
            res = json.loads(line)
        except json.JSONDecodeError as e:
            log.error(f"   ❌ Невалидный JSON строка {i}: {e}")
            continue

        k_name = res.get("custom_id", f"unknown_{i}")

        if "error" in res:
            log.error(f"   ❌ API-ошибка '{k_name}': {res['error']}")
            continue

        text = ""
        try:
            raw_response = res.get("response", {})
            text = raw_response["candidates"][0]["content"]["parts"][0]["text"]
        except (KeyError, IndexError, TypeError) as e:
            log.error(f"   ❌ Нет текста для '{k_name}': {e}")
            continue

        parsed = safe_json_parse(text)

        final_data = {
            "komplekt":  k_name,
            "batch_id":  job.name,
            "timestamp": datetime.now().isoformat(),
            "result":    parsed,
            "raw_text":  text if parsed is None else None
        }

        out_path = results_dir / f"{k_name}.json"
        try:
            with open(out_path, "w", encoding="utf-8") as f:
                json.dump(final_data, f, indent=2, ensure_ascii=False)
            count += 1
            status = "✅" if parsed else "⚠️ (raw)"
            log.info(f"   {status} {k_name}")
        except Exception as e:
            log.error(f"   ❌ Ошибка записи '{k_name}': {e}")

    log.info(f"🎉 Готово! {count}/{len(lines)} комплектов сохранено в {results_dir}")

    # Очистка загруженных файлов из File API
    for fname in entry.get("uploaded_files", []):
        try:
            client.files.delete(name=fname)
        except Exception:
            pass

    update_registry_status(entry["batch_name"], "COLLECTED")


# ══════════════════════════════════════════════════════
# ДОПОЛНИТЕЛЬНЫЕ КОМАНДЫ
# ══════════════════════════════════════════════════════

def cmd_check(args):
    from google import genai
    if not API_KEY:
        log.error("❌ Нет ключа"); return

    client = genai.Client(api_key=API_KEY)
    batch_name = args.batch_id

    try:
        job = client.batches.get(name=batch_name)
        state = job.state.name
        print(f"\n📋 Батч: {batch_name}")
        print(f"   Статус: {state}")

        stats = getattr(job, "batch_stats", None)
        if stats:
            print(f"   Всего:   {getattr(stats, 'total_request_count', '?')}")
            print(f"   Успешно: {getattr(stats, 'success_request_count', '?')}")
            print(f"   Ошибки:  {getattr(stats, 'failed_request_count', '?')}")

        if state == "JOB_STATE_SUCCEEDED":
            print(f"\n   ✅ Готово! Забрать: python prepare_true_batch.py collect {batch_name}")
    except Exception as e:
        log.error(f"❌ {e}")


def cmd_collect(args):
    from google import genai
    if not API_KEY:
        log.error("❌ Нет ключа"); return

    results_dir = Path(args.results_dir)
    results_dir.mkdir(parents=True, exist_ok=True)
    client = genai.Client(api_key=API_KEY)
    batch_name = args.batch_id

    # Ищем запись в реестре
    reg = load_registry()
    entry = None
    for b in reg["batches"]:
        if b["batch_name"] == batch_name:
            entry = b; break

    if not entry:
        entry = {"batch_name": batch_name, "status": "?", "keys": [], "uploaded_files": []}

    try:
        job = client.batches.get(name=batch_name)
        state = job.state.name

        if state == "JOB_STATE_SUCCEEDED":
            download_results(client, job, entry, results_dir)
        elif state in ("JOB_STATE_PENDING", "JOB_STATE_RUNNING"):
            log.info(f"⏳ Батч ещё работает ({state}). Запускаем polling...")
            poll_and_collect(client, entry, results_dir)
        else:
            log.error(f"❌ Статус: {state}")
    except Exception as e:
        log.error(f"❌ {e}")


def cmd_list(args):
    reg = load_registry()
    if not reg["batches"]:
        print("📭 Реестр пуст"); return

    icons = {
        "SUBMITTED": "📤", "JOB_STATE_SUCCEEDED": "✅", "COLLECTED": "📦",
        "JOB_STATE_FAILED": "❌", "JOB_STATE_EXPIRED": "💀",
        "JOB_STATE_RUNNING": "⏳", "JOB_STATE_PENDING": "🕐", "TIMEOUT": "⏰"
    }

    print(f"\n{'═'*70}")
    print(f" РЕЕСТР БАТЧЕЙ ({len(reg['batches'])} шт)")
    print(f"{'═'*70}")

    for e in reg["batches"]:
        st = e.get("status", "?")
        ic = icons.get(st, "❓")
        print(f"\n  {ic} {e['batch_name']}")
        print(f"     Создан:   {e.get('created_at', '?')}")
        print(f"     Статус:   {st}")
        if e.get("keys"):
            print(f"     Комплекты: {', '.join(e['keys'][:5])}")

    print(f"\n{'═'*70}")

    # Свежий статус с API
    if API_KEY:
        try:
            from google import genai
            client = genai.Client(api_key=API_KEY)
            print("\n🔄 Живой статус:")
            for e in reg["batches"]:
                try:
                    j = client.batches.get(name=e["batch_name"])
                    print(f"   {e['batch_name']}: {j.state.name}")
                except Exception as ex:
                    print(f"   {e['batch_name']}: ❌ {str(ex)[:50]}")
        except ImportError:
            pass


# ══════════════════════════════════════════════════════
# ТОЧКА ВХОДА
# ══════════════════════════════════════════════════════

if __name__ == "__main__":
    _default_data = r"C:\Users\Владимир\Desktop\VAllround_Labs\data_batches\batch_1"
    _default_res  = str(SCRIPT_DIR.parent / "data_batches" / "batch_1_results")

    parser = argparse.ArgumentParser(
        description="VAllround Batch Master v3.1",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Workflow:
  python prepare_true_batch.py prepare                  # Обзор комплектов
  python prepare_true_batch.py submit                   # Отправить + ждать + забрать
  python prepare_true_batch.py check  batches/xxx       # Проверить статус
  python prepare_true_batch.py collect batches/xxx      # Забрать результаты
  python prepare_true_batch.py list                     # Все батчи
        """
    )
    sub = parser.add_subparsers(dest="command")

    for cmd in ("prepare", "submit"):
        p = sub.add_parser(cmd)
        p.add_argument("--data-dir", default=_default_data)
        p.add_argument("--results-dir", default=_default_res)

    p_chk = sub.add_parser("check")
    p_chk.add_argument("batch_id")

    p_col = sub.add_parser("collect")
    p_col.add_argument("batch_id")
    p_col.add_argument("--results-dir", default=_default_res)

    sub.add_parser("list")

    args = parser.parse_args()

    cmds = {
        "prepare": cmd_prepare, "submit": cmd_submit,
        "check": cmd_check, "collect": cmd_collect, "list": cmd_list
    }
    if args.command in cmds:
        cmds[args.command](args)
    else:
        parser.print_help()
