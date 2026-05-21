"""
Handler Registry — Автоматическая регистрация и диспетчеризация обработчиков.

Использование:

    from handler_registry import register, dispatch

    @register("add_task")
    def handle_add_task(data: dict, **kwargs) -> tuple[bool, str | None]:
        ...

    # В main.py:
    success, result = dispatch("add_task", data, available_files=files)
"""
import logging
from typing import Callable

logger = logging.getLogger(__name__)

# Тип обработчика: (data: dict, **kwargs) -> tuple[bool, str | None]
HandlerFn = Callable[..., tuple[bool, str | None]]

_handlers: dict[str, HandlerFn] = {}


def register(action: str):
    """
    Декоратор для регистрации обработчика действия.

    Пример:
        @register("add_task")
        def handle_add_task(data, available_files=None):
            ...
    """
    def wrapper(fn: HandlerFn) -> HandlerFn:
        if action in _handlers:
            logger.warning(f"Handler for '{action}' is being overridden: {_handlers[action].__name__} -> {fn.__name__}")
        _handlers[action] = fn
        logger.debug(f"Registered handler: {action} -> {fn.__name__}")
        return fn
    return wrapper


def dispatch(action: str, data: dict, **kwargs) -> tuple[bool, str | None]:
    """
    Вызывает зарегистрированный обработчик для указанного действия.

    Args:
        action: Имя действия (add_task, finance, add_media, etc.)
        data: Словарь данных от LLM
        **kwargs: Дополнительные параметры (available_files, etc.)

    Returns:
        (success, result_or_none)

    Raises:
        ValueError: Если обработчик для action не зарегистрирован
    """
    handler = _handlers.get(action)
    if handler is None:
        logger.error(f"No handler registered for action: '{action}'")
        raise ValueError(f"Unknown action: {action}")

    logger.info(f"Dispatching '{action}' -> {handler.__name__}")
    return handler(data, **kwargs)


def get_registered_actions() -> list[str]:
    """Возвращает список всех зарегистрированных действий."""
    return list(_handlers.keys())


def is_registered(action: str) -> bool:
    """Проверяет, зарегистрирован ли обработчик для действия."""
    return action in _handlers
