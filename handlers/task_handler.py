"""
Обработчик добавления задач (add_task).
"""
import logging
import dateparser

from config import get_vault_path
from handler_registry import register
from utils.file_helpers import resolve_file_path, append_to_file, full_path

logger = logging.getLogger(__name__)

@register("add_task")
def handle_add_task(data: dict, *, available_files: list[str] | None = None) -> tuple[bool, str | None]:
    """
    Создаёт задачу в формате Obsidian Tasks и записывает в целевой файл.
    
    Возвращает (success, target_file_or_none).
    """
    task_text = data.get("task_text", "Пустая задача")
    target_file = data.get("target_file", "00_Inbox.md")
    raw_time = data.get("raw_time")
    recurrence = data.get("recurrence")
    tags = data.get("tags", [])

    # Fallback: если available_files не передан
    if available_files is None:
        from utils.file_helpers import get_available_files
        available_files = get_available_files()

    # Резолвим файл
    target_file = resolve_file_path(target_file, available_files)

    # Формируем теги (без дублирования #task)
    if isinstance(tags, list):
        tags_str = " ".join(t for t in tags if t.startswith("#"))
    else:
        tags_str = str(tags)

    # Парсим дату
    due_date = ""
    if raw_time:
        try:
            parsed = dateparser.parse(
                raw_time,
                languages=["ru"],
                settings={"PREFER_DATES_FROM": "future"}
            )
            if parsed:
                due_date = parsed.strftime("%Y-%m-%d")
        except Exception as e:
            logger.warning(f"Не удалось распарсить дату '{raw_time}': {e}")

    # Собираем строку задачи
    parts = [f"- [ ] {task_text}"]
    if recurrence:
        parts.append(f"🔁 {recurrence}")
    if due_date:
        parts.append(f"📅 {due_date}")
    if tags_str:
        parts.append(tags_str)

    task_line = " ".join(parts)

    # Добавляем подзадачи с отступами
    subtasks = data.get("subtasks", [])
    lines_to_write = [task_line]
    if isinstance(subtasks, list):
        for subtask in subtasks:
            if subtask.strip():
                lines_to_write.append(f"    - [ ] {subtask.strip()}")

    content_to_write = "\n".join(lines_to_write)

    # Записываем
    file_path = full_path(target_file)
    success = append_to_file(file_path, content_to_write)


    if success:
        logger.info(f"Задача добавлена в {target_file}: {task_text}")
        return True, target_file
    else:
        return False, None


import hashlib
import time
from utils.git_sync import git_push

def get_task_hash(rel_path: str, line_content: str) -> str:
    """Генерирует стабильный короткий хэш для идентификации задачи."""
    return hashlib.md5(f"{rel_path}:{line_content.strip()}".encode("utf-8")).hexdigest()[:12]

def get_interactive_tasks(limit: int = 30) -> list[dict]:
    """Возвращает список активных задач с уникальными ID, файлами и подзадачами."""
    import os
    from utils.file_helpers import get_available_files, full_path
    
    files = get_available_files()
    tasks = []
    
    for f in files:
        path = full_path(f)
        if not os.path.exists(path):
            continue
            
        try:
            with open(path, "r", encoding="utf-8") as file:
                lines = file.readlines()
                
            i = 0
            while i < len(lines):
                line = lines[i]
                stripped = line.strip()
                if stripped.startswith("- [ ]"):
                    task_id = get_task_hash(f, stripped)
                    task_text = stripped[5:].strip()
                    
                    # Ищем подзадачи ниже по списку
                    subtasks = []
                    parent_indent_len = len(line) - len(line.lstrip())
                    
                    j = i + 1
                    while j < len(lines):
                        next_line = lines[j]
                        next_stripped = next_line.strip()
                        if not next_stripped:
                            j += 1
                            continue
                        
                        next_indent_len = len(next_line) - len(next_line.lstrip())
                        if next_indent_len > parent_indent_len and (next_stripped.startswith("- [ ]") or next_stripped.startswith("- [x]")):
                            subtasks.append({
                                "text": next_stripped[5:].strip(),
                                "done": next_stripped.startswith("- [x]")
                            })
                            j += 1
                        else:
                            break
                            
                    tasks.append({
                        "id": task_id,
                        "text": task_text,
                        "file": f,
                        "line_content": stripped,
                        "subtasks": subtasks
                    })
                    if len(tasks) >= limit:
                        return tasks
                i += 1
        except Exception as e:
            logger.error(f"Ошибка чтения задач в {f}: {e}")
            continue
            
    return tasks

def complete_task_by_id(task_id: str) -> tuple[bool, str | None, str | None]:
    """
    Находит задачу по ID, заменяет - [ ] на - [x] и добавляет текущую дату.
    Возвращает (success, file_path, task_text).
    """
    import os
    from utils.file_helpers import get_available_files, full_path
    
    files = get_available_files()
    for f in files:
        path = full_path(f)
        if not os.path.exists(path):
            continue
            
        try:
            with open(path, "r", encoding="utf-8") as file:
                lines = file.readlines()
                
            for idx, line in enumerate(lines):
                stripped = line.strip()
                if stripped.startswith("- [ ]") and get_task_hash(f, stripped) == task_id:
                    task_text = stripped[5:].strip()
                    today = time.strftime("%Y-%m-%d")
                    new_stripped = stripped.replace("- [ ]", "- [x]", 1)
                    if "✅" not in new_stripped:
                        new_stripped = f"{new_stripped} ✅ {today}"
                        
                    indent = line[:len(line) - len(line.lstrip())]
                    lines[idx] = f"{indent}{new_stripped}\n"
                    
                    with open(path, "w", encoding="utf-8") as file:
                        file.writelines(lines)
                        
                    git_push(f"Auto: Выполнена задача: {task_text[:50]}")
                    return True, f, task_text
        except Exception as e:
            logger.error(f"Ошибка при выполнении задачи {task_id} в {f}: {e}")
            
    return False, None, None

def delete_task_by_id(task_id: str) -> tuple[bool, str | None, str | None]:
    """
    Находит задачу по ID и полностью удаляет её (и её подзадачи) из файла.
    Возвращает (success, file_path, task_text).
    """
    import os
    from utils.file_helpers import get_available_files, full_path
    
    files = get_available_files()
    for f in files:
        path = full_path(f)
        if not os.path.exists(path):
            continue
            
        try:
            with open(path, "r", encoding="utf-8") as file:
                lines = file.readlines()
                
            for idx, line in enumerate(lines):
                stripped = line.strip()
                if stripped.startswith("- [ ]") and get_task_hash(f, stripped) == task_id:
                    task_text = stripped[5:].strip()
                    parent_indent_len = len(line) - len(line.lstrip())
                    
                    lines_to_keep = lines[:idx]
                    
                    # Пропускаем саму задачу и её подзадачи
                    j = idx + 1
                    while j < len(lines):
                        next_line = lines[j]
                        next_stripped = next_line.strip()
                        if not next_stripped:
                            j += 1
                            continue
                        
                        next_indent_len = len(next_line) - len(next_line.lstrip())
                        if next_indent_len > parent_indent_len and (next_stripped.startswith("- [ ]") or next_stripped.startswith("- [x]")):
                            j += 1
                        else:
                            break
                            
                    lines_to_keep.extend(lines[j:])
                    
                    with open(path, "w", encoding="utf-8") as file:
                        file.writelines(lines_to_keep)
                        
                    git_push(f"Auto: Удалена задача: {task_text[:50]}")
                    return True, f, task_text
        except Exception as e:
            logger.error(f"Ошибка при удалении задачи {task_id} в {f}: {e}")
            
    return False, None, None

def send_tasks_page(bot, chat_id: int, page: int = 1, edit_message_id: int = None):
    """Отправляет или обновляет страницу со списком задач и inline-кнопками управления."""
    tasks = get_interactive_tasks(limit=100)
    per_page = 5
    total_pages = (len(tasks) + per_page - 1) // per_page if tasks else 1
    
    if page < 1:
        page = 1
    if page > total_pages:
        page = total_pages
        
    start_idx = (page - 1) * per_page
    end_idx = start_idx + per_page
    page_tasks = tasks[start_idx:end_idx]
    
    if not tasks:
        text = "✅ *Все задачи выполнены!*\n_Нет незавершённых задач._"
        keyboard = {"inline_keyboard": []}
    else:
        text = f"📋 *Задачи в работе (страница {page}/{total_pages}):*\n\n"
        keyboard = {"inline_keyboard": []}
        
        for idx, t in enumerate(page_tasks, 1):
            num = start_idx + idx
            sub_count = len(t["subtasks"])
            sub_str = f" · 🧩 подзадач: {sub_count}" if sub_count > 0 else ""
            text += f"*{num}. {t['text']}*\n📁 `{t['file']}`{sub_str}\n\n"
            
            keyboard["inline_keyboard"].append([
                {"text": "✅ Готово", "callback_data": f"task_done:{t['id']}:{page}"},
                {"text": "🗑️ Удалить", "callback_data": f"task_delete:{t['id']}:{page}"}
            ])
            
        # Пагинация
        nav_row = []
        if page > 1:
            nav_row.append({"text": "⬅️ Назад", "callback_data": f"tasks_page:{page-1}"})
        nav_row.append({"text": f"• {page}/{total_pages} •", "callback_data": "noop"})
        if page < total_pages:
            nav_row.append({"text": "Вперёд ➡️", "callback_data": f"tasks_page:{page+1}"})
        keyboard["inline_keyboard"].append(nav_row)
        
    if edit_message_id:
        bot.edit_message(chat_id, edit_message_id, text, reply_markup=keyboard)
    else:
        bot.send_message(chat_id, text, reply_markup=keyboard)
