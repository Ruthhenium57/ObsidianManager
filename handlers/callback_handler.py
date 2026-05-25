"""
Callback Handler — обработка inline-кнопок Telegram.

Поток подтверждения:
    1. Пользователь пишет текст → LLM анализирует → бот показывает превью
    2. Бот отправляет кнопки [✅ Записать] [✏️ Изменить] [❌ Отмена]
    3. Пользователь нажимает → callback_query → обработка здесь:
       - confirm → execute_actions_fn()
       - edit    → бот запрашивает уточнение, ждёт следующего сообщения
       - cancel  → отменяем, убираем кнопки

Pending actions хранятся в памяти с TTL 10 минут.
"""
import time
import logging
from typing import Callable

logger = logging.getLogger(__name__)

# TTL для pending-действий (секунды)
_PENDING_TTL = 600  # 10 минут

# Хранилище ожидающих подтверждения: {callback_id: PendingAction}
_pending: dict[str, dict] = {}

# Хранилище чатов, ожидающих уточнения после "Изменить": {chat_id: callback_id}
_awaiting_edit: dict[int, str] = {}


# ─── Pending Actions API ─────────────────────────────────────

def store_pending(callback_id: str, actions: list[dict], chat_id: int,
                  user_text: str, available_files: list[str]):
    """
    Сохраняет набор LLM-действий в ожидании подтверждения.

    Args:
        callback_id: Уникальный ID для кнопки (формат: "confirm:{uid}")
        actions: Список dict-ов от LLM (как из route_query)
        chat_id: ID чата пользователя
        user_text: Исходное сообщение пользователя
        available_files: Список файлов vault на момент запроса
    """
    _pending[callback_id] = {
        "actions": actions,
        "chat_id": chat_id,
        "user_text": user_text,
        "available_files": available_files,
        "created_at": time.time(),
    }
    logger.debug(f"Stored pending action: {callback_id}")
    _cleanup_expired()


def pop_pending(callback_id: str) -> dict | None:
    """
    Извлекает и удаляет pending-действие по ID.

    Returns:
        Словарь с данными или None если не найдено / истёк TTL.
    """
    entry = _pending.pop(callback_id, None)
    if entry is None:
        return None
    if time.time() - entry["created_at"] > _PENDING_TTL:
        logger.info(f"Pending action expired: {callback_id}")
        return None
    return entry


def peek_pending(callback_id: str) -> dict | None:
    """Читает pending-действие БЕЗ удаления (для режима edit)."""
    entry = _pending.get(callback_id)
    if entry is None:
        return None
    if time.time() - entry["created_at"] > _PENDING_TTL:
        _pending.pop(callback_id, None)
        return None
    return entry


def _cleanup_expired():
    """Удаляет истёкшие pending-записи."""
    now = time.time()
    expired = [k for k, v in _pending.items() if now - v["created_at"] > _PENDING_TTL]
    for k in expired:
        del _pending[k]
    if expired:
        logger.debug(f"Cleaned {len(expired)} expired pending actions")


# ─── Edit Mode API ───────────────────────────────────────────

def set_awaiting_edit(chat_id: int, confirm_id: str, preview_message_id: int):
    """Помечает чат как ожидающий уточнения пользователя после 'Изменить'."""
    _awaiting_edit[chat_id] = {
        "confirm_id": confirm_id,
        "preview_message_id": preview_message_id,
        "ts": time.time(),
    }


def pop_awaiting_edit(chat_id: int) -> dict | None:
    """Извлекает и очищает состояние ожидания edit для данного чата."""
    entry = _awaiting_edit.pop(chat_id, None)
    if entry and time.time() - entry["ts"] > _PENDING_TTL:
        return None
    return entry


def is_awaiting_edit(chat_id: int) -> bool:
    """Проверяет, ожидает ли данный чат уточнения после 'Изменить'."""
    entry = _awaiting_edit.get(chat_id)
    if not entry:
        return False
    if time.time() - entry["ts"] > _PENDING_TTL:
        _awaiting_edit.pop(chat_id, None)
        return False
    return True


# ─── Preview Builder ─────────────────────────────────────────

def build_preview(llm_responses: list[dict]) -> str:
    """
    Строит превью действий для показа пользователю перед подтверждением.
    Поддерживает все action'ы фаз 1-3.
    """
    lines = ["🔍 *Предпросмотр:*\n"]

    action_labels = {
        "add_task":       ("📝", "Задача"),
        "finance":        ("💰", "Финансы"),
        "add_media":      ("🎬", "Медиа"),
        "write_to_file":  ("📄", "Заметка"),
        "ask_llm":        ("💬", "Вопрос"),
        "add_reminder":   ("⏰", "Напоминание"),
        "add_bookmark":   ("🔖", "Закладка"),
        "add_book":       ("📚", "Книга"),
        "log_habit":      ("🔥", "Привычка"),
        "add_habit":      ("🔥", "Новая привычка"),
        "list_reminders": ("⏰", "Список напоминаний"),
    }

    for i, resp in enumerate(llm_responses, 1):
        action = resp.get("action", "unknown")
        emoji, label = action_labels.get(action, ("⚙️", action))

        if action == "add_task":
            text = resp.get("task_text", "")
            target = resp.get("target_file", "00_Inbox.md")
            tags = " ".join(resp.get("tags", []))
            raw_time = resp.get("raw_time", "")
            subtasks = resp.get("subtasks", [])
            line = f"{i}. {emoji} *{label}:* `{text}`"
            if target != "00_Inbox.md":
                line += f"\n   📁 `{target}`"
            if raw_time:
                line += f" · 📅 {raw_time}"
            if tags:
                line += f"\n   {tags}"
            if subtasks:
                subtasks_str = "\n".join(f"     ↳ ☐ {st}" for st in subtasks if st.strip())
                if subtasks_str:
                    line += f"\n{subtasks_str}"


        elif action == "finance":
            amount   = resp.get("amount", 0)
            currency = resp.get("currency", "BYN")
            fin_type = resp.get("fin_type", "Расход")
            category = resp.get("category", "Прочее")
            desc     = resp.get("description", "")
            cp       = resp.get("counterparty", "")
            line = f"{i}. {emoji} *{label}:* {amount} {currency}\n   `{fin_type}` · {category}"
            if desc:
                line += f"\n   _{desc}_"
            if cp:
                line += f"\n   👤 {cp}"

        elif action == "add_media":
            title  = resp.get("title", "")
            rating = resp.get("rating", 0)
            status = resp.get("status", "Завершено")
            mtype  = resp.get("media_type", "")
            line = f"{i}. {emoji} *{label}:* `{title}`\n   {status}"
            if mtype:
                line += f" · {'🎬 Фильм' if mtype == 'movie' else '📺 Сериал'}"
            if rating:
                line += f" · ⭐ {rating}/10"

        elif action == "write_to_file":
            target  = resp.get("target_file", "00_Inbox.md")
            content = resp.get("content", "")
            preview = content[:80] + "..." if len(content) > 80 else content
            line = f"{i}. {emoji} *{label}* → `{target}`\n   _{preview}_"

        elif action == "ask_llm":
            question = resp.get("question", "")
            line = f"{i}. {emoji} *Вопрос:* _{question}_"

        elif action == "add_reminder":
            text     = resp.get("text", "")
            raw_time = resp.get("raw_time", "")
            line = f"{i}. {emoji} *{label}:* _{text}_"
            if raw_time:
                line += f"\n   📅 {raw_time}"

        elif action == "add_bookmark":
            url   = resp.get("url", "")
            title = resp.get("title", "") or url[:50]
            desc  = resp.get("description", "")
            tags  = " ".join(resp.get("tags", []))
            line  = f"{i}. {emoji} *{label}:* [{title}]({url})"
            if desc:
                line += f"\n   _{desc}_"
            if tags:
                line += f"\n   {tags}"

        elif action == "add_book":
            title   = resp.get("title", "")
            author  = resp.get("author", "")
            status  = resp.get("status", "В планах")
            rating  = resp.get("rating", 0)
            line = f"{i}. {emoji} *{label}:* `{title}`"
            if author:
                line += f" — {author}"
            line += f"\n   {status}"
            if rating:
                line += f" · ⭐ {rating}/10"

        elif action in ("log_habit", "add_habit"):
            habit = resp.get("habit", "")
            line  = f"{i}. {emoji} *{label}:* `{habit}`"

        elif action == "track_health":
            weight = resp.get("weight")
            sleep = resp.get("sleep_hours")
            mood = resp.get("mood")
            symptoms = resp.get("symptoms", [])
            raw_time = resp.get("raw_time", "")
            
            parts = []
            if weight is not None:
                parts.append(f"⚖️ Вес: {weight} кг")
            if sleep is not None:
                parts.append(f"😴 Сон: {sleep} ч")
            if mood:
                parts.append(f"😊 Настроение: {mood}")
            if symptoms:
                parts.append(f"🩺 Симптомы: {', '.join(symptoms)}")
                
            line = f"{i}. {emoji} *Здоровье:*\n   " + "\n   ".join(parts)
            if raw_time:
                line += f"\n   📅 Дата: {raw_time}"


        else:
            content = resp.get("content") or resp.get("text") or ""
            preview = content[:60] + "..." if len(content) > 60 else content
            line = f"{i}. {emoji} `{action}`" + (f"\n   _{preview}_" if preview else "")

        lines.append(line)

    # Добавляем reply если есть
    replies = [r.get("reply", "") for r in llm_responses if r.get("reply")]
    if replies:
        lines.append("")
        lines.append("🤖 " + " · ".join(replies))

    return "\n".join(lines)


def build_confirm_keyboard(confirm_id: str, cancel_id: str,
                           with_edit: bool = True) -> list[list[dict]]:
    """
    Возвращает матрицу inline-кнопок для подтверждения.

    Args:
        confirm_id: callback_data для кнопки "Записать"
        cancel_id:  callback_data для кнопки "Отмена"
        with_edit:  добавить кнопку "Изменить" (по умолчанию True)
    """
    edit_id = confirm_id.replace("confirm:", "edit:", 1)
    row = [{"text": "✅ Записать", "callback_data": confirm_id}]
    if with_edit:
        row.append({"text": "✏️ Изменить", "callback_data": edit_id})
    row.append({"text": "❌ Отмена", "callback_data": cancel_id})
    return [row]


# ─── Callback Query Processing ───────────────────────────────

def handle_callback_query(bot, callback_query: dict,
                          execute_actions_fn: Callable) -> None:
    """
    Обрабатывает нажатие inline-кнопки.

    Поддерживает: confirm: / edit: / cancel:
    """
    callback_id = callback_query.get("id")
    data        = callback_query.get("data", "")
    chat_id     = callback_query.get("message", {}).get("chat", {}).get("id")
    message_id  = callback_query.get("message", {}).get("message_id")

    logger.info(f"Callback: data='{data}', chat={chat_id}")

    # ─── Подтверждение ───
    if data.startswith("confirm:"):
        pending = pop_pending(data)
        if pending is None:
            bot.answer_callback_query(
                callback_id,
                "⏰ Время истекло. Отправьте сообщение заново.",
                show_alert=True
            )
            bot.edit_message(chat_id, message_id, "⏰ _Время ожидания истекло._")
            return

        bot.answer_callback_query(callback_id, "✅ Записываю...")
        bot.edit_message(chat_id, message_id, "⏳ _Выполняю..._")
        execute_actions_fn(
            actions=pending["actions"],
            chat_id=pending["chat_id"],
            available_files=pending["available_files"],
            user_text=pending["user_text"],
            preview_message_id=message_id,
        )

    # ─── Изменить ───
    elif data.startswith("edit:"):
        # Превращаем edit: обратно в confirm: для поиска pending
        confirm_id = data.replace("edit:", "confirm:", 1)
        pending = peek_pending(confirm_id)
        if pending is None:
            bot.answer_callback_query(
                callback_id,
                "⏰ Время истекло. Отправьте сообщение заново.",
                show_alert=True
            )
            bot.edit_message(chat_id, message_id, "⏰ _Время ожидания истекло._")
            return

        bot.answer_callback_query(callback_id, "✏️ Введите уточнение...")
        # Убираем кнопки, просим пользователя написать
        original_text = pending.get("user_text", "")
        bot.edit_message(
            chat_id, message_id,
            f"✏️ *Редактирование*\n\nОригинал: _{original_text}_\n\n"
            f"Напишите уточнённую версию запроса или введите `/cancel` для отмены."
        )
        # Запоминаем, что ждём уточнения от этого чата
        set_awaiting_edit(chat_id, confirm_id, message_id)
        logger.info(f"Edit mode activated for chat {chat_id}, pending={confirm_id}")

    # ─── Отмена ───
    elif data.startswith("cancel:"):
        confirm_key = data.replace("cancel:", "confirm:", 1)
        pop_pending(confirm_key)
        # Также очищаем edit-ожидание если было
        _awaiting_edit.pop(chat_id, None)
        bot.answer_callback_query(callback_id, "❌ Отменено")
        bot.edit_message(chat_id, message_id, "❌ _Действие отменено._")

    # ─── Период статистики ───
    elif data.startswith("stats_period:"):
        days = int(data.split(":")[1])
        bot.answer_callback_query(callback_id, f"📊 Обновляю...")
        bot.delete_message(chat_id, message_id)
        from handlers.stats_handler import handle_stats_command
        handle_stats_command(bot, chat_id, days=days)

    # ─── Интерактивные задачи ───
    elif data.startswith("task_done:"):
        _, task_id, page = data.split(":")
        page = int(page)
        from handlers.task_handler import complete_task_by_id, send_tasks_page
        success, f, text = complete_task_by_id(task_id)
        if success:
            bot.answer_callback_query(callback_id, f"✅ Выполнено: {text[:40]}")
            send_tasks_page(bot, chat_id, page=page, edit_message_id=message_id)
        else:
            bot.answer_callback_query(callback_id, "❌ Задача не найдена", show_alert=True)

    elif data.startswith("task_delete:"):
        _, task_id, page = data.split(":")
        page = int(page)
        from handlers.task_handler import delete_task_by_id, send_tasks_page
        success, f, text = delete_task_by_id(task_id)
        if success:
            bot.answer_callback_query(callback_id, f"🗑️ Удалено: {text[:40]}")
            send_tasks_page(bot, chat_id, page=page, edit_message_id=message_id)
        else:
            bot.answer_callback_query(callback_id, "❌ Задача не найдена", show_alert=True)

    elif data.startswith("tasks_page:"):
        _, page = data.split(":")
        page = int(page)
        from handlers.task_handler import send_tasks_page
        bot.answer_callback_query(callback_id, "🔄 Загрузка...")
        send_tasks_page(bot, chat_id, page=page, edit_message_id=message_id)

    # ─── Главное меню ───
    elif data.startswith("menu:"):
        action = data.split(":")[1]
        
        if action == "main":
            from main import send_menu
            send_menu(bot, chat_id, edit_message_id=message_id)
            
        elif action == "tasks":
            from handlers.task_handler import send_tasks_page
            send_tasks_page(bot, chat_id, page=1, edit_message_id=message_id)
            
        elif action == "spend":
            from handlers.quick_finance import send_quick_spend_categories
            send_quick_spend_categories(bot, chat_id, edit_message_id=message_id)
            
        elif action == "stats":
            bot.delete_message(chat_id, message_id)
            from handlers.stats_handler import handle_stats_command
            handle_stats_command(bot, chat_id, days=30)
            
        elif action == "habits":
            from handlers.habit_handler import send_habits_check_menu
            send_habits_check_menu(bot, chat_id, edit_message_id=message_id)
            
        elif action == "reminders":
            from handlers.reminder_handler import format_reminders
            keyboard = {"inline_keyboard": [[{"text": "🏠 Главное меню", "callback_data": "menu:main"}]]}
            bot.edit_message(chat_id, message_id, format_reminders(), reply_markup=keyboard)
            
        elif action == "bookmarks":
            from handlers.bookmark_handler import get_recent_bookmarks
            keyboard = {"inline_keyboard": [[{"text": "🏠 Главное меню", "callback_data": "menu:main"}]]}
            bot.edit_message(chat_id, message_id, get_recent_bookmarks(), reply_markup=keyboard)
            
        elif action == "movies":
            from handlers.digest_handler import generate_movies_summary
            keyboard = {"inline_keyboard": [[{"text": "🏠 Главное меню", "callback_data": "menu:main"}]]}
            bot.edit_message(chat_id, message_id, generate_movies_summary(), reply_markup=keyboard)
            
        elif action == "books":
            from handlers.book_handler import get_books_summary
            keyboard = {"inline_keyboard": [[{"text": "🏠 Главное меню", "callback_data": "menu:main"}]]}
            bot.edit_message(chat_id, message_id, get_books_summary(None), reply_markup=keyboard)
            
        elif action == "health":
            from handlers.health_handler import get_health_menu
            get_health_menu(bot, chat_id, edit_message_id=message_id)
            
        elif action == "digest":
            from handlers.digest_handler import generate_daily_digest
            keyboard = {"inline_keyboard": [[{"text": "🏠 Главное меню", "callback_data": "menu:main"}]]}
            bot.edit_message(chat_id, message_id, generate_daily_digest(), reply_markup=keyboard)
            
        elif action == "sync":
            bot.edit_message(chat_id, message_id, "🔄 *Синхронизация...*")
            from utils.git_sync import git_pull, git_push
            pull_ok, pull_msg = git_pull()
            push_ok, push_msg = git_push("Auto: Ручная синхронизация из меню")
            status_text = (
                "🔄 *Синхронизация завершена*\n\n"
                f"📥 Git Pull: {'✅ OK' if pull_ok else f'❌ Ошибка: {pull_msg}'}\n"
                f"📤 Git Push: {'✅ OK' if push_ok else f'❌ Ошибка: {push_msg}'}\n"
            )
            keyboard = {"inline_keyboard": [[{"text": "🏠 Главное меню", "callback_data": "menu:main"}]]}
            bot.edit_message(chat_id, message_id, status_text, reply_markup=keyboard)
            
        elif action == "help":
            from main import _help_text
            keyboard = {"inline_keyboard": [[{"text": "🏠 Главное меню", "callback_data": "menu:main"}]]}
            bot.edit_message(chat_id, message_id, _help_text(), reply_markup=keyboard)

    # ─── Быстрая отметка привычек ───
    elif data.startswith("habit_check:"):
        _, habit_name = data.split(":", 1)
        from handlers.habit_handler import _log_completion, get_streak_celebration, send_habits_check_menu
        _log_completion(habit_name)
        celebration = get_streak_celebration(habit_name)
        bot.answer_callback_query(callback_id, f"✅ {habit_name} отмечен!\n{celebration}", show_alert=True)
        send_habits_check_menu(bot, chat_id, edit_message_id=message_id)

    # ─── Быстрая трата ───
    elif data.startswith("spend_cat:"):
        _, category = data.split(":")
        from handlers.quick_finance import start_spend_session
        start_spend_session(bot, chat_id, category, callback_id, message_id)

    # ─── Быстрый ввод настроения ───
    elif data.startswith("mood:"):
        _, mood_status = data.split(":")
        mood_mapping = {
            "excelent": "Отличное 😊",
            "good": "Нормальное 😐",
            "tired": "Усталость 😴",
            "bad": "Плохое 😰"
        }
        mood_text = mood_mapping.get(mood_status, "Нормальное 😐")
        from handlers.health_handler import log_mood_today, get_health_menu
        log_mood_today(mood_text)
        bot.answer_callback_query(callback_id, f"✅ Записано настроение: {mood_text}")
        get_health_menu(bot, chat_id, edit_message_id=message_id)

    elif data == "noop":
        bot.answer_callback_query(callback_id, "")

    else:
        bot.answer_callback_query(callback_id, "Неизвестная команда")
        logger.warning(f"Unknown callback data: {data}")
