"""
Модуль slash-команд ObsidianManager.

Поддерживает простую регистрацию команд через декоратор @register_command
и автогенерацию текста справки (/help).
"""
import logging
from telegram_bot import TelegramBot
from utils import audit

logger = logging.getLogger(__name__)

# Реестр команд
_COMMAND_REGISTRY = {}


def register_command(cmd_name: str, desc: str):
    """Декоратор для регистрации slash-команды в реестре."""
    def decorator(fn):
        _COMMAND_REGISTRY[cmd_name.lower()] = {
            "fn": fn,
            "description": desc
        }
        return fn
    return decorator


@register_command("/help", "❓ Список команд")
def cmd_help(bot: TelegramBot, chat_id: int, args: str):
    bot.send_message(chat_id, _help_text())


@register_command("/start", "❓ Запуск бота и справка")
def cmd_start(bot: TelegramBot, chat_id: int, args: str):
    bot.send_message(chat_id, _help_text())


@register_command("/menu", "🏠 Главное меню-дашборд")
def cmd_menu(bot: TelegramBot, chat_id: int, args: str):
    from menu_controller import send_menu
    send_menu(bot, chat_id)


@register_command("/search", "🔍 Поиск по заметкам: `/search финансы`")
def cmd_search(bot: TelegramBot, chat_id: int, args: str):
    if not args:
        bot.send_message(chat_id, "❌ Укажите запрос: `/search финансы`")
    else:
        from utils.embeddings import search as rag_search, format_search_results
        from handlers.search_handler import handle_search
        results = rag_search(args, top_k=5)
        msg = format_search_results(args, results)
        if not results:
            msg = handle_search(args)
        bot.send_message(chat_id, msg)


@register_command("/tasks", "📋 Список незавершённых задач")
def cmd_tasks(bot: TelegramBot, chat_id: int, args: str):
    from handlers.task_handler import send_tasks_page
    send_tasks_page(bot, chat_id, page=1)


@register_command("/finance", "💰 Финансовая сводка за месяц")
def cmd_finance(bot: TelegramBot, chat_id: int, args: str):
    from handlers.finance_handler import get_finance_summary
    bot.send_message(chat_id, get_finance_summary())


@register_command("/spend", "💸 Быстрая запись траты без LLM")
def cmd_spend(bot: TelegramBot, chat_id: int, args: str):
    from handlers.quick_finance import send_quick_spend_categories
    send_quick_spend_categories(bot, chat_id)


@register_command("/movies", "🎬 Список последних добавленных фильмов")
def cmd_movies(bot: TelegramBot, chat_id: int, args: str):
    from handlers.digest_handler import generate_movies_summary
    bot.send_message(chat_id, generate_movies_summary())


@register_command("/digest", "📋 Суточный дайджест заметок")
def cmd_digest(bot: TelegramBot, chat_id: int, args: str):
    from handlers.digest_handler import generate_daily_digest
    bot.send_message(chat_id, generate_daily_digest())


@register_command("/sync", "🔄 Ручная синхронизация с Git")
def cmd_sync(bot: TelegramBot, chat_id: int, args: str):
    bot.send_message(chat_id, "🔄 *Синхронизация...*")
    from utils.git_sync import git_pull, git_push
    from utils.embeddings import invalidate_index
    
    pull_ok, pull_msg = git_pull()
    push_ok, push_msg = git_push("Auto: Ручная синхронизация")
    try:
        invalidate_index()
        rag_status = "✅ OK"
    except Exception as e:
        rag_status = f"❌ Ошибка: {e}"
        
    status_text = (
        "🔄 *Результаты синхронизации:*\n\n"
        f"📥 Git Pull: {'✅ OK' if pull_ok else f'❌ Ошибка: {pull_msg}'}\n"
        f"📤 Git Push: {'✅ OK' if push_ok else f'❌ Ошибка: {push_msg}'}\n"
        f"🧠 Индекс RAG: {rag_status}"
    )
    bot.send_message(chat_id, status_text)


@register_command("/history", "📜 История последних действий бота")
def cmd_history(bot: TelegramBot, chat_id: int, args: str):
    limit = int(args) if args.isdigit() else 10
    bot.send_message(chat_id, audit.format_history(limit=limit))


@register_command("/undo", "↩️ Отмена действия: `/undo` или `/undo ID`")
def cmd_undo(bot: TelegramBot, chat_id: int, args: str):
    if args.isdigit():
        result = audit.perform_undo_by_id(int(args))
    else:
        records = audit.get_recent(limit=1)
        if records:
            result = audit.perform_undo_by_id(records[0]["id"])
        else:
            result = "↩️ _История действий пуста._"
    bot.send_message(chat_id, result)


@register_command("/clear", "🧹 Очистить историю диалога с LLM")
def cmd_clear(bot: TelegramBot, chat_id: int, args: str):
    from utils.conversation import clear_history
    clear_history(chat_id)
    bot.send_message(chat_id, "🧹 _История разговора очищена._")


@register_command("/reminders", "⏰ Предстоящие напоминания")
def cmd_reminders(bot: TelegramBot, chat_id: int, args: str):
    from handlers.reminder_handler import format_reminders
    bot.send_message(chat_id, format_reminders())


@register_command("/bookmarks", "🔖 Закладки: `/bookmarks` или `/bookmarks запрос`")
def cmd_bookmarks(bot: TelegramBot, chat_id: int, args: str):
    from handlers.bookmark_handler import get_recent_bookmarks, search_bookmarks
    if args:
        bot.send_message(chat_id, search_bookmarks(args))
    else:
        bot.send_message(chat_id, get_recent_bookmarks())


@register_command("/books", "📚 Книжный трекер: `/books` или `/books Читаю`")
def cmd_books(bot: TelegramBot, chat_id: int, args: str):
    from handlers.book_handler import get_books_summary
    bot.send_message(chat_id, get_books_summary(args or None))


@register_command("/habits", "🔥 Привычки на этой неделе")
def cmd_habits(bot: TelegramBot, chat_id: int, args: str):
    from handlers.habit_handler import get_habit_stats
    bot.send_message(chat_id, get_habit_stats())


@register_command("/stats", "📊 Статистика: `/stats` или `/stats 7`")
def cmd_stats(bot: TelegramBot, chat_id: int, args: str):
    from handlers.stats_handler import handle_stats_command
    days = int(args) if args.isdigit() else 30
    handle_stats_command(bot, chat_id, days=days)


@register_command("/weekly", "📊 Еженедельный дайджест успехов")
def cmd_weekly(bot: TelegramBot, chat_id: int, args: str):
    from handlers.stats_handler import generate_weekly_report
    bot.send_message(chat_id, generate_weekly_report())


def handle_command(bot: TelegramBot, chat_id: int, text: str) -> bool:
    """
    Обрабатывает slash-команды.
    Возвращает True если команда обработана, иначе False.
    """
    parts = text.strip().split(maxsplit=1)
    cmd = parts[0].lower()
    args = parts[1].strip() if len(parts) > 1 else ""

    if cmd in _COMMAND_REGISTRY:
        try:
            _COMMAND_REGISTRY[cmd]["fn"](bot, chat_id, args)
            return True
        except Exception as e:
            logger.error(f"Error executing command '{cmd}': {e}", exc_info=True)
            bot.send_message(chat_id, f"❌ _Ошибка при выполнении команды `{cmd}`: {e}_")
            return True
    return False


def _help_text() -> str:
    """Генерирует динамический текст справки на основе зарегистрированных команд."""
    lines = [
        "🧠 *Obsidian Manager — Команды*\n",
        "📝 Просто напишите текст — бот сам определит действие:",
        "• _Задача_ → добавит в проект",
        "• _Финансы_ → запишет трату",
        "• _Фильм/сериал_ → создаст карточку",
        "• _Книга_ → запишет в трекер книг",
        "• _Напомни_ → создаст напоминание",
        "• _Ссылка_ → сохранит закладку",
        "• _Сделал зарядку_ → отметит привычку",
        "• _Заметка_ → сохранит текст",
        "• _Вопрос_ → ответит как ассистент\n",
        "🎤 Голосовые сообщения распознаются автоматически",
        "📸 Фото — анализируются через Vision-модель\n",
        "*Slash-команды:*"
    ]
    for cmd, info in sorted(_COMMAND_REGISTRY.items()):
        if cmd == "/start":  # Пропускаем дублирование start
            continue
        lines.append(f"{cmd} — {info['description']}")
        
    return "\n".join(lines)
