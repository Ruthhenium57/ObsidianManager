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
