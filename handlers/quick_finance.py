"""
Quick Finance — быстрый ввод трат без использования LLM для экономии токенов и времени.
"""
import time
import re
import logging
from handlers.finance_handler import handle_finance
from utils.file_helpers import get_expenses_today
from utils.git_sync import git_push
from utils import audit

logger = logging.getLogger(__name__)

# Хранилище сессий: {chat_id: {"category": "Еда", "ts": 1716...}}
_spend_sessions: dict[int, dict] = {}
_SPEND_TTL = 300  # 5 минут

def is_awaiting_spend(chat_id: int) -> bool:
    """Проверяет, ожидает ли чат ввода суммы трат."""
    session = _spend_sessions.get(chat_id)
    if not session:
        return False
    if time.time() - session["ts"] > _SPEND_TTL:
        _spend_sessions.pop(chat_id, None)
        return False
    return True

def send_quick_spend_categories(bot, chat_id: int, edit_message_id: int = None):
    """Отправляет клавиатуру выбора категорий трат."""
    text = "💸 *Быстрая трата — выберите категорию:* "
    
    keyboard = {
        "inline_keyboard": [
            [
                {"text": "🍔 Еда", "callback_data": "spend_cat:Еда"},
                {"text": "🚕 Транспорт", "callback_data": "spend_cat:Транспорт"}
            ],
            [
                {"text": "🏠 Жилье/Прочее", "callback_data": "spend_cat:Прочее"},
                {"text": "💊 Спорт/Здоровье", "callback_data": "spend_cat:Спорт/Здоровье"}
            ],
            [
                {"text": "🎮 Хобби/Игры", "callback_data": "spend_cat:Хобби/Игры"},
                {"text": "📱 Подписки/Софт", "callback_data": "spend_cat:Подписки/Софт"}
            ],
            [
                {"text": "💼 Техника", "callback_data": "spend_cat:Техника"},
                {"text": "💸 Переводы", "callback_data": "spend_cat:Переводы"}
            ],
            [
                {"text": "🏠 Главное меню", "callback_data": "menu:main"}
            ]
        ]
    }
    
    if edit_message_id:
        bot.edit_message(chat_id, edit_message_id, text, reply_markup=keyboard)
    else:
        bot.send_message(chat_id, text, reply_markup=keyboard)

def start_spend_session(bot, chat_id: int, category: str, callback_id: str, message_id: int):
    """Инициализирует сессию ввода суммы для выбранной категории."""
    _spend_sessions[chat_id] = {
        "category": category,
        "ts": time.time()
    }
    
    text = (
        f"💸 Выбрана категория: *{category}*\n\n"
        "Напишите сумму расхода и описание через пробел.\n"
        "👉 Пример: `15 кофе с круассаном`"
    )
    
    bot.answer_callback_query(callback_id, f"Выбрана категория: {category}")
    bot.edit_message(chat_id, message_id, text)

def process_spend_input(bot, chat_id: int, text: str, available_files: list[str]):
    """Обрабатывает введенные пользователем сумму и описание."""
    session = _spend_sessions.pop(chat_id, None)
    if not session:
        return
        
    category = session["category"]
    parts = text.strip().split(maxsplit=1)
    
    if not parts:
        bot.send_message(chat_id, "❌ Ввод пустой. Сессия быстрой траты отменена.")
        return
        
    raw_amount = parts[0].replace(",", ".")
    try:
        amount = float(raw_amount)
    except ValueError:
        # Возвращаем сессию назад, так как ввод неверный
        _spend_sessions[chat_id] = session
        bot.send_message(chat_id, "❌ Сумма должна быть числом! Попробуйте еще раз.\nПример: `15 кофе с круассаном`")
        return
        
    description = parts[1].strip() if len(parts) > 1 else "Расход"
    
    # Запись через стандартный finance handler
    finance_data = {
        "action": "finance",
        "fin_type": "Расход",
        "category": category,
        "amount": amount,
        "currency": "BYN",
        "description": description
    }
    
    success, target = handle_finance(finance_data, available_files=available_files)
    
    if success and target:
        # Аудит
        audit.log_action("finance", target, f"{amount} BYN на {description}", text)
        # Git Push
        git_push(f"Bot: Быстрая трата {amount} BYN")
        
        # Общие траты за сегодня
        today_total = get_expenses_today()
        
        bot.send_message(
            chat_id,
            f"✅ *Успешно записано!*\n"
            f"💸 *{description}*: `{amount:.2f} BYN` → {category}\n\n"
            f"💰 *Всего расходов сегодня:* `{today_total:.2f} BYN`"
        )
    else:
        bot.send_message(chat_id, "❌ Не удалось сохранить финансовую запись. Пожалуйста, попробуйте позже.")
