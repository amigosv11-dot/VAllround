import os
import datetime

def compile_memory():
    """Сборка файлов памяти в единый текущий контекст."""
    root_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    memory_dir = os.path.join(root_dir, "документы", "память")
    output_file = os.path.join(memory_dir, ".current_session_context.md")

    if not os.path.exists(memory_dir):
        print("Папка памяти не найдена.")
        return

    files_to_compile = [
        "SHARED_CONTEXT.md",
        "OPUS_PROFILE.md",
        "GEMINI_PROFILE.md"
    ]

    compiled_content = f"<!-- Автоматически скомпилированный контекст сессии от {datetime.date.today()} -->\n\n"

    for filename in files_to_compile:
        filepath = os.path.join(memory_dir, filename)
        if os.path.exists(filepath):
            with open(filepath, "r", encoding="utf-8") as f:
                compiled_content += f.read() + "\n\n"

    # Чтение последних записей из LESSONS_LEARNED.md
    lessons_file = os.path.join(memory_dir, "LESSONS_LEARNED.md")
    if os.path.exists(lessons_file):
        with open(lessons_file, "r", encoding="utf-8") as f:
            lines = f.readlines()
            # Берем последние 50 строк (или весь файл, если он короткий)
            recent_lessons = "".join(lines[-50:])
            compiled_content += "## 📚 Недавние уроки (из LESSONS_LEARNED.md)\n"
            compiled_content += recent_lessons

    with open(output_file, "w", encoding="utf-8") as f:
        f.write(compiled_content)

    print(f"Контекст успешно скомпилирован: {output_file}")

if __name__ == "__main__":
    compile_memory()
