"""
Модуль отрисовки главного интерактивного меню-дашборда ObsidianManager.
"""
import logging
from telegram_bot import TelegramBot

logger = logging.getLogger(__name__)


def send_menu(bot: TelegramBot, chat_id: int, edit_message_id: int = None):
    """Отправляет или обновляет главное меню-дашборд бота с актуальными статами."""
    from handlers.task_handler import get_interactive_tasks
    from handlers.habit_handler import get_habits_today_status
    from utils.file_helpers import get_expenses_today
    
    active_tasks = len(get_interactive_tasks(limit=200))
    expenses_today = get_expenses_today()
    completed_habits, uncompleted_habits = get_habits_today_status()
    completed_habits_count = len(completed_habits)
    total_habits = completed_habits_count + len(uncompleted_habits)
    
    text = (
        "🏠 *Obsidian Manager*\n\n"
        f"📊 *Сегодня:*\n"
        f"• Активных задач: `{active_tasks}`\n"
        f"• Трат сегодня: `{expenses_today:.2f} BYN`\n"
        f"• Привычек отмечено: `{completed_habits_count}/{total_habits}`\n\n"
        "Выберите нужное действие ниже:"
    )
    
    keyboard = {
        "inline_keyboard": [
            [
                {"text": "📋 Задачи", "callback_data": "menu:tasks"},
                {"text": "💸 Быстрая трата", "callback_data": "menu:spend"},
                {"text": "📊 Статы", "callback_data": "menu:stats"}
            ],
            [
                {"text": "🔥 Привычки", "callback_data": "menu:habits"},
                {"text": "⏰ Напоминания", "callback_data": "menu:reminders"},
                {"text": "🔖 Закладки", "callback_data": "menu:bookmarks"}
            ],
            [
                {"text": "🎬 Кино", "callback_data": "menu:movies"},
                {"text": "📚 Книги", "callback_data": "menu:books"},
                {"text": "🏥 Здоровье", "callback_data": "menu:health"}
            ],
            [
                {"text": "📋 Дайджест", "callback_data": "menu:digest"},
                {"text": "🔄 Синхр.", "callback_data": "menu:sync"},
                {"text": "❓ Помощь", "callback_data": "menu:help"}
            ]
        ]
    }
    
    if edit_message_id:
        bot.edit_message(chat_id, edit_message_id, text, reply_markup=keyboard)
    else:
        bot.send_message(chat_id, text, reply_markup=keyboard)
