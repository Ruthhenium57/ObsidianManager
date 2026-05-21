"""
Обработчик записи заметок в файл (write_to_file).
"""
import logging

from handler_registry import register
from utils.file_helpers import resolve_file_path, append_to_file, full_path

logger = logging.getLogger(__name__)


@register("write_to_file")
def handle_write_to_file(data: dict, *, available_files: list[str] | None = None) -> tuple[bool, str | None]:
    """
    Записывает свободный текст в указанный файл vault.
    
    Возвращает (success, target_file_or_none).
    """
    target_file = data.get("target_file", "00_Inbox.md")
    content = data.get("content", "")

    if not content.strip():
        logger.warning("Пустой контент для записи, пропускаем")
        return False, None

    # Fallback: если available_files не передан
    if available_files is None:
        from utils.file_helpers import get_available_files
        available_files = get_available_files()

    # Резолвим файл
    target_file = resolve_file_path(target_file, available_files)

    # Записываем
    file_path = full_path(target_file)
    success = append_to_file(file_path, content)

    if success:
        logger.info(f"Заметка записана в {target_file}")
        return True, target_file
    else:
        return False, None
