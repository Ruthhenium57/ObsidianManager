"""
Pydantic-модели для валидации ответов LLM-маршрутизатора.

Каждый action имеет свою модель с чёткой типизацией.
Модели используются для:
1. Валидации JSON от LLM
2. Дефолтных значений
3. Документации структуры данных
"""
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field


# ─── Enums ──────────────────────────────────────────────────

class FinType(str, Enum):
    EXPENSE = "Расход"
    INCOME = "Доход"
    LENT = "Дал_в_долг"
    BORROWED = "Взял_в_долг"
    INSTALLMENT = "Рассрочка"
    SUBSCRIPTION = "Подписка"


class FinCategory(str, Enum):
    FOOD = "Еда"
    TRANSPORT = "Транспорт"
    SOFTWARE = "Подписки/Софт"
    TECH = "Техника"
    HEALTH = "Спорт/Здоровье"
    HOBBY = "Хобби/Игры"
    TRANSFERS = "Переводы"
    OTHER = "Прочее"


class Currency(str, Enum):
    BYN = "BYN"
    USD = "USD"
    EUR = "EUR"
    RUB = "RUB"


class MediaType(str, Enum):
    MOVIE = "movie"
    TV = "tv"


class MediaStatus(str, Enum):
    COMPLETED = "Завершено"
    PLANNED = "В планах"
    REWATCH = "Пересмотреть"


# ─── Action Models ──────────────────────────────────────────

class AddTaskAction(BaseModel):
    """Добавление задачи в проект."""
    action: Literal["add_task"]
    task_text: str = Field(description="Чёткая формулировка задачи")
    target_file: str = Field(default="00_Inbox.md", description="Целевой файл")
    raw_time: str | None = Field(default=None, description="Фраза времени для парсинга")
    recurrence: str | None = Field(default=None, description="Цикл повторения")
    tags: list[str] = Field(default_factory=list, description="Теги задачи")
    subtasks: list[str] = Field(default_factory=list, description="Список подзадач")
    reply: str = Field(default="", description="Ответ пользователю")



class FinanceAction(BaseModel):
    """Запись финансовой операции."""
    action: Literal["finance"]
    fin_type: FinType = Field(default=FinType.EXPENSE)
    category: FinCategory = Field(default=FinCategory.OTHER)
    amount: float = Field(gt=0, description="Сумма операции")
    currency: Currency = Field(default=Currency.BYN)
    counterparty: str = Field(default="", description="Контрагент (только для долгов)")
    description: str = Field(default="", description="Краткое описание")
    reply: str = Field(default="", description="Ответ пользователю")


class AddMediaAction(BaseModel):
    """Добавление фильма/сериала."""
    action: Literal["add_media"]
    title: str = Field(description="Название фильма/сериала")
    media_type: MediaType = Field(default=MediaType.MOVIE)
    rating: int = Field(default=0, ge=0, le=10, description="Оценка пользователя")
    review: str = Field(default="", description="Отзыв")
    status: MediaStatus = Field(default=MediaStatus.COMPLETED)
    reply: str = Field(default="", description="Ответ пользователю")


class WriteToFileAction(BaseModel):
    """Запись свободного текста в файл."""
    action: Literal["write_to_file"]
    target_file: str = Field(default="00_Inbox.md")
    content: str = Field(description="Текст для записи")
    reply: str = Field(default="", description="Ответ пользователю")


class AskLLMAction(BaseModel):
    """Вопрос к ассистенту."""
    action: Literal["ask_llm"]
    question: str = Field(description="Вопрос пользователя")
    context_files: list[str] = Field(default_factory=list, description="Файлы контекста")
    reply: str = Field(default="", description="Ответ пользователю")


class TrackHealthAction(BaseModel):
    """Запись показателей здоровья."""
    action: Literal["track_health"]
    weight: float | None = Field(default=None, description="Вес в кг")
    sleep_hours: float | None = Field(default=None, description="Длительность сна в часах")
    mood: str | None = Field(default=None, description="Настроение / самочувствие")
    symptoms: list[str] = Field(default_factory=list, description="Симптомы или жалобы")
    raw_time: str | None = Field(default=None, description="Дата / время замера")
    reply: str = Field(default="", description="Ответ пользователю")


class AddReminderAction(BaseModel):
    """Добавление напоминания."""
    action: Literal["add_reminder"]
    text: str = Field(description="О чём напомнить (чётко и кратко)")
    raw_time: str = Field(description="Фраза времени из запроса")
    reply: str = Field(default="", description="Ответ пользователю")


class AddBookmarkAction(BaseModel):
    """Сохранение закладки/ссылки."""
    action: Literal["add_bookmark"]
    url: str = Field(description="Полная ссылка (URL)")
    title: str = Field(default="", description="Название ресурса")
    description: str = Field(default="", description="Краткое описание")
    tags: list[str] = Field(default_factory=list, description="Теги")
    category: str = Field(default="Прочее", description="Категория")
    reply: str = Field(default="", description="Ответ пользователю")


class AddBookAction(BaseModel):
    """Добавление или обновление статуса книги."""
    action: Literal["add_book"]
    title: str = Field(description="Название книги")
    author: str = Field(default="", description="Автор книги")
    status: str = Field(default="В планах", description="Статус")
    rating: int = Field(default=0, ge=0, le=10, description="Оценка от 1 до 10")
    review: str = Field(default="", description="Краткий отзыв")
    genre: str = Field(default="", description="Жанр книги")
    tags: list[str] = Field(default_factory=list, description="Теги")
    reply: str = Field(default="", description="Ответ пользователю")


class LogHabitAction(BaseModel):
    """Отметка о выполнении привычки сегодня."""
    action: Literal["log_habit"]
    habit: str = Field(description="Название привычки")
    reply: str = Field(default="", description="Ответ пользователю")


class AddHabitAction(BaseModel):
    """Добавление новой привычки в список."""
    action: Literal["add_habit"]
    habit: str = Field(description="Название новой привычки")
    reply: str = Field(default="", description="Ответ пользователю")


# ─── Validation ─────────────────────────────────────────────

# Маппинг action -> модель
ACTION_MODELS: dict[str, type[BaseModel]] = {
    "add_task": AddTaskAction,
    "finance": FinanceAction,
    "add_media": AddMediaAction,
    "write_to_file": WriteToFileAction,
    "ask_llm": AskLLMAction,
    "track_health": TrackHealthAction,
    "add_reminder": AddReminderAction,
    "add_bookmark": AddBookmarkAction,
    "add_book": AddBookAction,
    "log_habit": LogHabitAction,
    "add_habit": AddHabitAction,
}


def validate_llm_response(data: dict) -> BaseModel | None:
    """
    Валидирует JSON-ответ LLM через соответствующую Pydantic-модель.

    Returns:
        Валидированная модель или None при ошибке.
    """
    import logging
    logger = logging.getLogger(__name__)

    action = data.get("action")
    if isinstance(action, str):
        action = action.strip().strip(":")
        data["action"] = action

    if not action:
        logger.error("LLM response missing 'action' field")
        return None

    model_cls = ACTION_MODELS.get(action)
    if not model_cls:
        logger.warning(f"No validation model for action '{action}', passing through as-is")
        return None

    try:
        validated = model_cls.model_validate(data)
        logger.debug(f"Validated {action}: {validated.model_dump()}")
        return validated
    except Exception as e:
        logger.error(f"Validation failed for action '{action}': {e}")
        return None
