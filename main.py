"""
Obsidian Manager — Главный оркестратор.
Telegram-бот для управления базой знаний Obsidian.

Запуск: python main.py

Архитектура:
    get_updates (long polling) → process_update
        → handle_command (slash-команды)
        → handle_callback_query (inline-кнопки)
        → process_message (текст/голос)
            → route_query (LLM)
            → send_preview + confirmation keyboard
            → [пользователь нажимает ✅]
            → execute_actions (dispatch → handlers)
            → audit_log + git_push
"""
import os
import sys
import time
import uuid
import logging
from logging.handlers import RotatingFileHandler

# Добавляем корень проекта в path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config import load_config, get_vault_path, get_allowed_user_id
from telegram_bot import TelegramBot, TelegramFeedback
from llm_router import route_query, ask_llm_direct
from handler_registry import dispatch, is_registered
from utils.git_sync import git_pull, git_push
from utils.file_helpers import get_available_files, full_path
from utils import audit

# Импортируем handlers для регистрации через @register
import handlers  # noqa: F401

from handlers.voice_handler import handle_voice
from handlers.callback_handler import (
    store_pending, handle_callback_query,
    build_preview, build_confirm_keyboard,
    is_awaiting_edit, pop_awaiting_edit, pop_pending,
)
from commands import handle_command
from photo_processor import handle_photo
from menu_controller import send_menu


# ─── Логирование ────────────────────────────────────────────

def setup_logging():
    """Настраивает логирование в файл и консоль."""
    log_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
    os.makedirs(log_dir, exist_ok=True)
    log_file = os.path.join(log_dir, "obsidian_manager.log")

    fmt = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    )
    file_handler = RotatingFileHandler(
        log_file, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(fmt)

    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(fmt)

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.DEBUG)
    root_logger.addHandler(file_handler)
    root_logger.addHandler(console_handler)


logger = logging.getLogger(__name__)


# ─── Выполнение подтверждённых действий ─────────────────────

def execute_actions(bot: TelegramBot, actions: list[dict], chat_id: int,
                    available_files: list[str], user_text: str,
                    preview_message_id: int | None = None):
    """
    Выполняет список LLM-действий после подтверждения пользователем.
    Записывает каждое действие в аудит-лог и пушит в git.

    Args:
        bot: Экземпляр бота
        actions: Список dict-ов действий от LLM
        chat_id: ID чата
        available_files: Список файлов vault
        user_text: Исходное сообщение пользователя (для аудит-лога)
        preview_message_id: ID сообщения с preview (для редактирования)
    """
    changes_made = False
    done_targets = []
    replies = []

    for idx, llm_response in enumerate(actions):
        action = llm_response.get("action")
        reply = llm_response.get("reply", "")
        if reply:
            replies.append(reply)

        # ask_llm — особый случай, не пишет в vault
        if action == "ask_llm":
            question = llm_response.get("question", user_text)
            context_files = llm_response.get("context_files", [])
            context = ""
            for cf in context_files[:3]:
                try:
                    with open(full_path(cf), "r", encoding="utf-8") as f:
                        context += f"\n--- {cf} ---\n{f.read(2000)}\n"
                except Exception:
                    pass
            # 4.1 передаём chat_id для контекста разговора
            answer = ask_llm_direct(question, context, chat_id=chat_id)
            replies.append(answer)
            continue

        # ─── _photo — сохранение фото после vision-анализа ───
        if action == "_photo":
            vision_data = llm_response.get("vision", {})
            filename    = llm_response.get("filename", "")
            obs_link    = llm_response.get("obsidian_link", f"![[Attachments/{filename}]]")
            caption     = llm_response.get("caption", "")

            from utils.vision import VisionResult
            vision = VisionResult(vision_data)

            # Если по результатам vision рекомендовано добавление транзакции чека
            if vision.action == "finance" or vision.type == "receipt":
                fin_params = vision.to_finance_params(user_hint=caption)
                # Прикрепляем ссылку на фото чека к описанию транзакции
                fin_params["description"] = f"{fin_params['description']} {obs_link}"
                
                from handlers.finance_handler import handle_finance
                success, target = handle_finance(fin_params, available_files=available_files)
                if success and target:
                    audit.log_action("finance", target, f"{fin_params['description']}", user_text)
                    changes_made = True
                    done_targets.append(target)
                    continue

            # Если рекомендовано заведение задачи из фото
            elif vision.action == "add_task":
                task_data = {
                    "task_text": f"{vision.title} {obs_link}",
                    "due_date": None,
                    "subtasks": []
                }
                from handlers.task_handler import handle_add_task
                success, target = handle_add_task(task_data, available_files=available_files)
                if success and target:
                    audit.log_action("add_task", target, task_data["task_text"], user_text)
                    changes_made = True
                    done_targets.append(target)
                    continue

            # По умолчанию сохраняем как обычную заметку в 00_Inbox.md
            target = _save_photo_note(vision, filename, obs_link, available_files, caption)

            audit.log_action("photo", target, vision.title, user_text)
            changes_made = True
            done_targets.append(target)
            continue

        if not is_registered(action):
            logger.warning(f"No handler for action: {action}")
            continue

        try:
            success, result = dispatch(action, llm_response, available_files=available_files)
        except Exception as e:
            logger.error(f"Dispatch error for '{action}': {e}", exc_info=True)
            bot.send_message(chat_id, f"❌ _Ошибка выполнения `{action}`: {e}_")
            continue

        if success and result:
            changes_made = True
            done_targets.append(result)
            # Записываем в аудит-лог
            content_for_audit = (
                llm_response.get("content") or
                llm_response.get("task_text") or
                llm_response.get("description") or
                llm_response.get("title") or ""
            )
            audit.log_action(
                action=action,
                target=result,
                content=content_for_audit,
                user_msg=user_text,
            )

    # ─── Git push + RAG invalidation ───
    if changes_made:
        git_push(f"Bot: {user_text[:60]}")
        # 4.2 Сбрасываем индекс RAG после любой записи в vault
        try:
            from utils.embeddings import invalidate_index
            invalidate_index()
        except Exception:
            pass

    # ─── Финальный ответ ───
    if done_targets:
        # Редактируем preview-сообщение или шлём новое
        targets_str = ", ".join(f"`{t}`" for t in done_targets)
        reply_block = ("\n\n🤖 " + "\n".join(f"• {r}" for r in replies)) if replies else ""
        
        # Добавляем богатый контекст
        rich_info = []
        for action_dict in actions:
            act = action_dict.get("action")
            if act == "finance":
                from utils.file_helpers import get_expenses_today
                today_exp = get_expenses_today()
                rich_info.append(f"💸 *Траты за сегодня:* `{today_exp:.2f} BYN`")
            elif act == "add_task":
                from handlers.task_handler import get_interactive_tasks
                task_count = len(get_interactive_tasks(limit=200))
                rich_info.append(f"📋 *Всего задач в работе:* `{task_count}`")
            elif act == "log_habit":
                habit_name = (action_dict.get("habit") or action_dict.get("title") or "").strip()
                if habit_name:
                    from handlers.habit_handler import get_streak
                    streak = get_streak(habit_name)
                    rich_info.append(f"🔥 *Стрик по «{habit_name}»:* `{streak} дн.`")
                    
        rich_block = ("\n\n" + "\n".join(rich_info)) if rich_info else ""
        final_text = f"✅ *Готово!* Записано в {targets_str}{reply_block}{rich_block}"

        if preview_message_id:
            bot.edit_message(chat_id, preview_message_id, final_text)
        else:
            bot.send_message(chat_id, final_text)

    elif replies:
        reply_text = "\n\n".join(replies)
        answer = f"🤖 {reply_text}"
        if preview_message_id:
            bot.edit_message(chat_id, preview_message_id, answer)
        else:
            bot.send_message(chat_id, answer)

    else:
        if preview_message_id:
            bot.edit_message(chat_id, preview_message_id, "⚠️ _Нет результатов._")


# ─── LLM Обработка + Preview ────────────────────────────────

def process_message(bot: TelegramBot, chat_id: int, text: str,
                    available_files: list[str]) -> None:
    """
    LLM-маршрутизация → превью → кнопки подтверждения.
    Для ask_llm — выполняет сразу без подтверждения.
    """
    feedback = TelegramFeedback(bot, chat_id)
    feedback.update("🧠 `Анализирую запрос...`")

    # 4.1 передаём chat_id для поддержки контекста разговора
    llm_responses = route_query(text, chat_id=chat_id)

    if not llm_responses:
        error_msg = (
            "🤔 *Не удалось распознать запрос.*\n\n"
            "Попробуйте переформулировать его точнее.\n"
            "📝 *Примеры для ввода:*\n"
            "• _«добавь задачу сделать уборку»_\n"
            "• _«купил кофе 5 руб»_\n"
            "• _«посмотрел фильм Начало»_\n"
            "• _«зарядка выполнена»_\n"
            "• _«вес 78.5»_\n\n"
            "Или введите `/menu` для перехода к главному меню-дашборду."
        )
        feedback.update(error_msg)
        return

    # Если только ask_llm — выполняем сразу, без подтверждения
    if all(r.get("action") == "ask_llm" for r in llm_responses):
        feedback.update("💬 `Думаю над ответом...`")
        execute_actions(bot, llm_responses, chat_id, available_files, text,
                        preview_message_id=feedback.msg_id)
        feedback.msg_id = None  # не удалять — уже отредактировано
        return

    # Для всех остальных — показываем превью и просим подтверждения
    feedback.delete()

    uid = uuid.uuid4().hex[:12]
    confirm_id = f"confirm:{uid}"
    cancel_id  = f"cancel:{uid}"

    preview_text = build_preview(llm_responses)
    keyboard = build_confirm_keyboard(confirm_id, cancel_id)

    result = bot.send_inline_keyboard(chat_id, preview_text, keyboard)
    if result is None:
        bot.send_message(chat_id, "❌ _Не удалось отправить превью._")
        return

    # Сохраняем pending-действие
    store_pending(
        callback_id=confirm_id,
        actions=llm_responses,
        chat_id=chat_id,
        user_text=text,
        available_files=available_files,
    )





# ─── Обработка одного update ────────────────────────────────

def process_update(bot: TelegramBot, update: dict,
                   available_files: list[str]) -> None:
    """Обрабатывает один update из Telegram."""
    update_id = update.get("update_id")

    # ─── Callback Query (нажатие inline-кнопки) ───
    callback_query = update.get("callback_query")
    if callback_query:
        user_id = callback_query.get("from", {}).get("id")
        if user_id == get_allowed_user_id():
            handle_callback_query(
                bot=bot,
                callback_query=callback_query,
                execute_actions_fn=lambda **kw: execute_actions(bot, **kw),
            )
        bot.save_offset(update_id)
        return

    # ─── Message ───
    message = update.get("message", {})
    user_id = message.get("from", {}).get("id")

    if user_id != get_allowed_user_id():
        bot.save_offset(update_id)
        return

    chat_id = message.get("chat", {}).get("id", user_id)

    # ─── Голосовое ───
    voice = message.get("voice")
    if voice:
        logger.info("Обработка голосового сообщения...")
        transcribed = handle_voice(bot, voice.get("file_id"))
        if transcribed:
            logger.info(f"Распознано: {transcribed[:80]}")
            process_message(bot, chat_id, transcribed, available_files)
        else:
            bot.send_message(chat_id,
                "❌ _Не удалось распознать голосовое. Проверьте настройки Whisper API._")
        bot.save_offset(update_id)
        return

    # ─── Фото ───
    photo = message.get("photo")
    if photo:
        handle_photo(bot, chat_id, photo,
                     caption=message.get("caption", ""),
                     available_files=available_files)
        bot.save_offset(update_id)
        return

    # ─── Текст ───
    text = message.get("text", "")
    if not text:
        bot.save_offset(update_id)
        return

    logger.info(f"Сообщение: {text[:60]}...")

    from handlers.quick_finance import is_awaiting_spend, process_spend_input
    if not text.startswith("/") and is_awaiting_spend(chat_id):
        process_spend_input(bot, chat_id, text, available_files)
        bot.save_offset(update_id)
        return

    if text.startswith("/") and text.split()[0].lower() == "/cancel":
        # /cancel в режиме редактирования
        edit_state = pop_awaiting_edit(chat_id)
        if edit_state:
            confirm_id = edit_state["confirm_id"]
            pop_pending(confirm_id)
            bot.send_message(chat_id, "\u274c _Редактирование отменено._")
        else:
            handle_command(bot, chat_id, text)

    elif text.startswith("/"):
        handle_command(bot, chat_id, text)

    elif is_awaiting_edit(chat_id):
        # Режим редактирования: пользователь написал уточнённый запрос
        edit_state = pop_awaiting_edit(chat_id)
        confirm_id = edit_state["confirm_id"]
        # Удаляем старое pending
        pop_pending(confirm_id)
        logger.info(f"Edit re-route: {text[:60]}")
        # Перезапускаем LLM с новым текстом
        process_message(bot, chat_id, text, available_files)

    else:
        process_message(bot, chat_id, text, available_files)

    bot.save_offset(update_id)


def check_evening_checkin(bot: TelegramBot):
    """Проверяет время и отправляет вечерний опрос по привычкам и настроению в 22:00."""
    import os
    import time
    from datetime import datetime
    from config import get_allowed_user_id
    
    now = datetime.now()
    if now.hour != 22:
        return
        
    # Путь к файлу-маркеру
    marker_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "temp")
    os.makedirs(marker_dir, exist_ok=True)
    marker_path = os.path.join(marker_dir, "evening_checkin.last")
    today_str = now.strftime("%Y-%m-%d")
    
    if os.path.exists(marker_path):
        with open(marker_path, "r", encoding="utf-8") as f:
            last_date = f.read().strip()
        if last_date == today_str:
            return
            
    # Записываем маркер, чтобы не триггерить повторно сегодня
    with open(marker_path, "w", encoding="utf-8") as f:
        f.write(today_str)
        
    # Формируем опрос
    from handlers.habit_handler import get_habits_today_status
    completed, uncompleted = get_habits_today_status()
    
    user_id = get_allowed_user_id()
    text = "🌙 *Добрый вечер! Как прошёл день?*\n\n"
    
    keyboard = {"inline_keyboard": []}
    if uncompleted:
        text += f"Сегодня ещё не отмечены следующие привычки:\n" + "\n".join(f"• {h}" for h in uncompleted) + "\n\n"
        for h in uncompleted:
            keyboard["inline_keyboard"].append([{"text": f"✅ {h}", "callback_data": f"habit_check:{h}"}])
    else:
        text += "🎉 *Все привычки на сегодня выполнены! Ты супер!* 🔥\n\n"
        
    text += "Как вы себя чувствуете физически и морально? Выберите настроение:"
    
    keyboard["inline_keyboard"].extend([
        [
            {"text": "😊 Отлично", "callback_data": "mood:excelent"},
            {"text": "😐 Нормально", "callback_data": "mood:good"}
        ],
        [
            {"text": "😴 Устал", "callback_data": "mood:tired"},
            {"text": "😰 Плохо", "callback_data": "mood:bad"}
        ],
        [
            {"text": "⏭️ Пропустить", "callback_data": "menu:main"}
        ]
    ])
    
    bot.send_message(user_id, text, reply_markup=keyboard)


# ─── Главный цикл ───────────────────────────────────────────

def main():
    """Long polling → route → confirm → execute → git push."""
    import msvcrt
    try:
        global _lock_file
        _lock_file = open("bot.lock", "w")
        msvcrt.locking(_lock_file.fileno(), msvcrt.LK_NBLCK, 1)
    except (OSError, IOError):
        print("🚨 Ошибка: Ещё один экземпляр бота уже запущен! Завершение работы.")
        sys.exit(1)

    setup_logging()
    logger.info("=" * 50)
    logger.info("Запуск Obsidian Manager (long polling)")

    cfg = load_config()
    logger.info(f"Vault: {get_vault_path()}")

    # Инициализация БД
    audit.init_db()

    bot = TelegramBot()
    bot.set_commands()

    # Git pull при старте
    ok, err = git_pull()
    if not ok:
        logger.error(f"Git pull failed: {err}")
        bot.send_message(get_allowed_user_id(), f"⚠️ Git pull ошибка: `{err}`")

    bot.send_message(get_allowed_user_id(), "🟢 *Obsidian Manager запущен*")

    # ─── Long Polling Loop ───
    while True:
        try:
            available_files = get_available_files()
            updates = bot.get_updates(timeout=30)

            # Проверяем напоминания каждый цикл
            from handlers.reminder_handler import check_due_reminders
            check_due_reminders(bot, get_allowed_user_id())

            # Вечерний опрос по привычкам (22:00)
            try:
                check_evening_checkin(bot)
            except Exception as e:
                logger.error(f"Ошибка вечернего чекина: {e}")

            for update in updates:
                try:
                    process_update(bot, update, available_files)
                except Exception as e:
                    logger.error(f"Error processing update: {e}", exc_info=True)
                    uid = update.get("update_id")
                    if uid:
                        bot.save_offset(uid)

                time.sleep(0.5)

        except KeyboardInterrupt:
            logger.info("Остановка...")
            bot.send_message(get_allowed_user_id(), "🔴 *Obsidian Manager остановлен*")
            break
        except Exception as e:
            logger.error(f"Main loop error: {e}", exc_info=True)
            time.sleep(5)

    logger.info("Готово.")


if __name__ == "__main__":
    main()
