"""
Утилиты для работы с файлами Obsidian Vault.
"""
import os
import re
import logging

from config import get_vault_path

logger = logging.getLogger(__name__)

# Папки и файлы, исключённые из маршрутизации
_EXCLUDED_NAMES = {"Глобальный центр", "Кинотеатр", "Template", "Финансовая сводка"}


def get_available_files(vault_path: str | None = None) -> list[str]:
    """Возвращает список .md файлов, доступных для записи (без служебных)."""
    vault = vault_path or get_vault_path()
    result = []

    for root, dirs, files in os.walk(vault):
        # Пропускаем служебные папки
        if ".git" in root or ".obsidian" in root:
            continue

        for f in files:
            if not f.endswith(".md"):
                continue
            if any(exc in f for exc in _EXCLUDED_NAMES):
                continue

            rel_path = os.path.relpath(os.path.join(root, f), vault).replace("\\", "/")
            result.append(rel_path)

    return result


def get_files_with_context(vault_path: str | None = None) -> list[str]:
    """
    Возвращает список файлов с контекстом (description из frontmatter).
    Используется для промпта LLM.
    """
    vault = vault_path or get_vault_path()
    files_map = []

    for root, dirs, files in os.walk(vault):
        if ".git" in root or ".obsidian" in root:
            continue

        for f in files:
            if not f.endswith(".md"):
                continue
            if any(exc in f for exc in _EXCLUDED_NAMES):
                continue

            rel_path = os.path.relpath(os.path.join(root, f), vault).replace("\\", "/")
            full_path = os.path.join(root, f)

            context = ""
            try:
                with open(full_path, "r", encoding="utf-8") as file:
                    head = file.read(500)
                    match = re.search(r'^description:\s*"?([^"\n]+)"?', head, re.MULTILINE)
                    if match:
                        context = f" (Контекст: {match.group(1)})"
            except Exception:
                pass

            files_map.append(f"- {rel_path}{context}")

    return files_map


def append_to_file(filepath: str, content: str) -> bool:
    """Дописывает контент в конец файла."""
    try:
        with open(filepath, "a", encoding="utf-8") as f:
            f.write(f"\n{content}\n")
        logger.info(f"Записано в {os.path.basename(filepath)}")
        return True
    except Exception as e:
        logger.error(f"Ошибка записи в {filepath}: {e}")
        return False


def resolve_file_path(target_file: str, available_files: list[str]) -> str:
    """
    Проверяет, существует ли файл в vault.
    Если нет — возвращает default file.
    """
    from config import get_default_file, get_vault_path

    default = get_default_file()

    if target_file in available_files:
        return target_file

    # Попробуем найти по basename
    for f in available_files:
        if os.path.basename(f) == target_file:
            return f

    logger.warning(f"Файл '{target_file}' не найден. Используем '{default}'")
    return default


def full_path(relative: str) -> str:
    """Конвертирует относительный путь файла vault в абсолютный."""
    return os.path.join(get_vault_path(), relative)


def search_vault(query: str, max_results: int = 5) -> list[dict]:
    """
    Полнотекстовый поиск по содержимому vault.
    Возвращает список {'file': ..., 'line': ..., 'context': ...}
    """
    vault = get_vault_path()
    results = []
    query_lower = query.lower()

    for root, dirs, files in os.walk(vault):
        if ".git" in root or ".obsidian" in root:
            continue

        for f in files:
            if not f.endswith(".md"):
                continue

            full = os.path.join(root, f)
            rel = os.path.relpath(full, vault).replace("\\", "/")

            try:
                with open(full, "r", encoding="utf-8") as file:
                    for i, line in enumerate(file, 1):
                        if query_lower in line.lower():
                            # Контекст: сама строка, обрезанная до 120 символов
                            ctx = line.strip()
                            if len(ctx) > 120:
                                ctx = ctx[:120] + "..."
                            results.append({
                                "file": rel,
                                "line": i,
                                "context": ctx
                            })
                            if len(results) >= max_results:
                                return results
            except Exception:
                continue

    return results


def get_recent_tasks(limit: int = 10) -> list[str]:
    """Возвращает незавершённые задачи из всех файлов vault."""
    vault = get_vault_path()
    tasks = []

    for root, dirs, files in os.walk(vault):
        if ".git" in root or ".obsidian" in root:
            continue

        for f in files:
            if not f.endswith(".md"):
                continue

            full = os.path.join(root, f)
            rel = os.path.relpath(full, vault).replace("\\", "/")

            try:
                with open(full, "r", encoding="utf-8") as file:
                    for line in file:
                        stripped = line.strip()
                        if stripped.startswith("- [ ]"):
                            task_text = stripped[5:].strip()
                            tasks.append(f"📌 `{rel}`: {task_text}")
                            if len(tasks) >= limit:
                                return tasks
            except Exception:
                continue

    return tasks


def get_recent_finance(limit: int = 10) -> list[dict]:
    """Возвращает последние финансовые записи из 01_Finance.md."""
    finance_path = full_path("01_Finance.md")
    records = []

    if not os.path.exists(finance_path):
        return records

    try:
        with open(finance_path, "r", encoding="utf-8") as f:
            for line in f:
                stripped = line.strip()
                if "#finance" not in stripped:
                    continue

                record = {}
                # Парсим inline-поля Dataview
                for field in ["amount", "currency", "byn", "type", "category", "person"]:
                    match = re.search(rf'\[{field}::\s*([^\]]+)\]', stripped)
                    if match:
                        record[field] = match.group(1).strip()

                # Парсим описание (текст между 💸 и первым [)
                desc_match = re.search(r'💸\s*(.*?)\s*\[', stripped)
                if desc_match:
                    record["description"] = desc_match.group(1).strip()

                if record.get("amount"):
                    records.append(record)

    except Exception as e:
        logger.error(f"Ошибка чтения финансов: {e}")

    return records[-limit:]


def get_recent_movies(limit: int = 5) -> list[dict]:
    """Возвращает последние добавленные фильмы."""
    movies_dir = os.path.join(get_vault_path(), "Movies")
    if not os.path.isdir(movies_dir):
        return []

    movies = []
    files = []

    for f in os.listdir(movies_dir):
        if f.endswith(".md"):
            full = os.path.join(movies_dir, f)
            files.append((os.path.getmtime(full), f, full))

    # Сортируем по дате модификации (новые первые)
    files.sort(key=lambda x: x[0], reverse=True)

    for mtime, fname, full in files[:limit]:
        try:
            with open(full, "r", encoding="utf-8") as file:
                content = file.read(300)
                title_match = re.search(r'^title:\s*"?([^"\n]+)"?', content, re.MULTILINE)
                rating_match = re.search(r'^rating:\s*(\S+)', content, re.MULTILINE)
                year_match = re.search(r'^year:\s*(\S+)', content, re.MULTILINE)

                movies.append({
                    "title": title_match.group(1) if title_match else fname.replace(".md", ""),
                    "rating": rating_match.group(1) if rating_match else "?",
                    "year": year_match.group(1) if year_match else "?"
                })
        except Exception:
            continue

    return movies


def get_expenses_today() -> float:
    """Возвращает сумму расходов в BYN за сегодняшний день."""
    import time
    finance_path = full_path("01_Finance.md")
    if not os.path.exists(finance_path):
        return 0.0
        
    today_str = time.strftime("%Y-%m-%d")
    total = 0.0
    try:
        with open(finance_path, "r", encoding="utf-8") as f:
            for line in f:
                if today_str not in line:
                    continue
                if "#finance" not in line:
                    continue
                
                # Ищем [type:: Расход]
                type_match = re.search(r'\[type::\s*([^\]]+)\]', line)
                if type_match and type_match.group(1).strip() == "Расход":
                    # Ищем [byn:: <сумма>]
                    byn_match = re.search(r'\[byn::\s*([^\]]+)\]', line)
                    if byn_match:
                        try:
                            total += float(byn_match.group(1).strip())
                        except ValueError:
                            pass
    except Exception:
        pass
    return total
