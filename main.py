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
from utils.file_helpers import (
    get_available_files, full_path,
    get_recent_tasks, get_recent_finance
)
from utils import audit

# Импортируем handlers для регистрации через @register
import handlers  # noqa: F401

from handlers.search_handler import handle_search
from handlers.voice_handler import handle_voice
from handlers.digest_handler import (
    generate_daily_digest, generate_tasks_summary, generate_movies_summary
)
from handlers.callback_handler import (
    store_pending, handle_callback_query,
    build_preview, build_confirm_keyboard,
    is_awaiting_edit, pop_awaiting_edit, pop_pending,
)
from utils.vision import analyze_image, VisionResult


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
        final_text = f"✅ *Готово!* Записано в {targets_str}{reply_block}"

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
        feedback.update("❌ `Не удалось обработать запрос.`")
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


# ─── Обработка изображений ──────────────────────────────────

def handle_photo(bot: TelegramBot, chat_id: int, photo_list: list,
                 caption: str = "", available_files: list[str] | None = None):
    """
    Обработка фото:
    1. Скачиваем фото в Attachments/
    2. Анализируем vision LLM
    3. Показываем результат + кнопки [✅ Сохранить] [❌ Отмена]
    4. После подтверждения — запись в vault + git push
    """
    files = available_files or get_available_files()

    # ─ 1. Скачиваем фото ─
    feedback = TelegramFeedback(bot, chat_id)
    feedback.update("📥 `Скачиваю изображение...`")

    best_photo = photo_list[-1]
    file_id = best_photo["file_id"]

    attachments_dir = os.path.join(get_vault_path(), "Attachments")
    os.makedirs(attachments_dir, exist_ok=True)

    filename = f"photo_{int(time.time())}.jpg"
    save_path = os.path.join(attachments_dir, filename)

    if not bot.download_file(file_id, save_path):
        feedback.update("❌ `Ошибка скачивания фото.`")
        return

    # ─ 2. Vision-анализ ─
    feedback.update("🔍 `Анализирую изображение...`")
    vision = analyze_image(save_path, user_hint=caption)

    if vision is None:
        # Fallback: сохраняем без анализа
        audit.log_action("photo", f"Attachments/{filename}", filename, caption)
        feedback.update(f"✅ *Фото сохранено* (vision недоступен): `Attachments/{filename}`")
        git_push(f"Bot: фото {filename}")
        return

    # ─ 3. Preview + кнопки подтверждения ─
    feedback.delete()

    preview = _build_photo_preview(vision, filename, caption)
    uid = uuid.uuid4().hex[:12]
    confirm_id = f"confirm:photo:{uid}"
    cancel_id  = f"cancel:photo:{uid}"

    keyboard = build_confirm_keyboard(confirm_id, cancel_id)
    result = bot.send_inline_keyboard(chat_id, preview, keyboard)
    if result is None:
        # Не удалось отправить preview — сохраняем тихо
        _save_photo_note(vision, filename, obsidian_link, files, caption)
        audit.log_action("photo", "00_Inbox.md", vision.title, caption)
        git_push(f"Bot: фото {filename}")
        return

    # Сохраняем pending с action="_photo" для callback handler
    photo_actions = [{
        "action": "_photo",
        "filename": filename,
        "obsidian_link": obsidian_link,
        "vision": vision.raw,
        "caption": caption,
    }]
    store_pending(
        callback_id=confirm_id,
        actions=photo_actions,
        chat_id=chat_id,
        user_text=caption or f"Фото {filename}",
        available_files=files,
    )


def _build_photo_preview(vision: VisionResult, filename: str, caption: str) -> str:
    """Строит Telegram-превью после vision-анализа."""
    type_emojis = {
        "receipt": "🧾", "document": "📄", "screenshot": "🖥️",
        "note_handwritten": "✏️", "book_page": "📖", "whiteboard": "📊",
        "food": "🍲", "product": "📦", "person": "🧑",
        "place": "🏔️", "meme": "😄", "art": "🎨", "photo": "📸",
    }
    emoji = type_emojis.get(vision.type, "📸")

    lines = [
        f"{emoji} *{vision.title}*",
        f"_Тип: {vision.type}_",
        "",
        vision.description,
    ]

    if vision.extracted_text:
        preview_text = vision.extracted_text[:150]
        if len(vision.extracted_text) > 150:
            preview_text += "..."
        lines += ["", "📝 *Текст:*", f"```{preview_text}```"]

    if vision.tags:
        lines += ["", " ".join(vision.tags)]

    action_labels = {
        "finance":   "💰 Предложено записать как трату",
        "save_note": "💾 Сохранить заметку",
        "add_task":  "📝 Добавить задачу",
        "add_media": "🎥 Добавить медиа",
    }
    lines += ["", f"→ {action_labels.get(vision.action, '💾 Сохранить')}"]

    if caption:
        lines += ["", f"_Подпись: {caption}_"]

    lines += ["", f"`{filename}`"]
    return "\n".join(lines)


def _save_photo_note(vision: VisionResult, filename: str,
                     obsidian_link: str, available_files: list[str],
                     caption: str = "") -> str:
    """Записывает заметку по результату vision-анализа. Возвращает target файл."""
    from handlers.note_handler import handle_write_to_file

    note_content = vision.to_obsidian_note(obsidian_link)
    if caption and caption not in note_content:
        note_content += f"\n\n_Подпись: {caption}_"

    target = "00_Inbox.md"
    handle_write_to_file(
        {"target_file": target, "content": note_content},
        available_files=available_files,
    )
    return target


# ─── Slash-команды ──────────────────────────────────────────

def handle_command(bot: TelegramBot, chat_id: int, text: str) -> bool:
    """Обрабатывает slash-команды. Возвращает True если команда обработана."""
    cmd = text.strip().split()[0].lower()
    args = text.strip()[len(cmd):].strip()

    if cmd in ("/help", "/start"):
        bot.send_message(chat_id, _help_text())
        return True

    if cmd == "/search":
        if not args:
            bot.send_message(chat_id, "❌ Укажите запрос: `/search финансы`")
        else:
            # 4.2 RAG поиск — TF-IDF по всему vault
            from utils.embeddings import search, format_search_results
            results = search(args, top_k=5)
            msg = format_search_results(args, results)
            # Если в vault-секции нет TF-IDF — фаллбек на старый Grep-поиск
            if not results:
                msg = handle_search(args)
            bot.send_message(chat_id, msg)
        return True

    if cmd == "/tasks":
        bot.send_message(chat_id, generate_tasks_summary())
        return True

    if cmd == "/finance":
        from handlers.finance_handler import get_finance_summary
        bot.send_message(chat_id, get_finance_summary())
        return True

    if cmd == "/movies":
        bot.send_message(chat_id, generate_movies_summary())
        return True

    if cmd == "/digest":
        bot.send_message(chat_id, generate_daily_digest())
        return True

    if cmd == "/history":
        limit = int(args) if args.isdigit() else 10
        bot.send_message(chat_id, audit.format_history(limit=limit))
        return True

    if cmd == "/undo":
        if args.isdigit():
            # Undo по ID из аудит-лога
            result = audit.perform_undo_by_id(int(args))
        else:
            # Undo последнего действия
            records = audit.get_recent(limit=1)
            if records:
                result = audit.perform_undo_by_id(records[0]["id"])
            else:
                result = "↩️ _История действий пуста._"
        bot.send_message(chat_id, result)
        return True

    if cmd == "/clear":
        # 4.1 Очистка истории разговора
        from utils.conversation import clear_history
        clear_history(chat_id)
        bot.send_message(chat_id, "🧹 _История разговора очищена._")
        return True

    if cmd == "/reminders":
        from handlers.reminder_handler import format_reminders
        bot.send_message(chat_id, format_reminders())
        return True

    if cmd == "/bookmarks":
        from handlers.bookmark_handler import get_recent_bookmarks, search_bookmarks
        if args:
            bot.send_message(chat_id, search_bookmarks(args))
        else:
            bot.send_message(chat_id, get_recent_bookmarks())
        return True

    if cmd == "/books":
        from handlers.book_handler import get_books_summary
        bot.send_message(chat_id, get_books_summary(args or None))
        return True

    if cmd == "/habits":
        from handlers.habit_handler import get_habit_stats
        bot.send_message(chat_id, get_habit_stats())
        return True

    if cmd == "/stats":
        from handlers.stats_handler import handle_stats_command
        days = int(args) if args.isdigit() else 30
        handle_stats_command(bot, chat_id, days=days)
        return True

    if cmd == "/weekly":
        from handlers.stats_handler import generate_weekly_report
        bot.send_message(chat_id, generate_weekly_report())
        return True

    return False


def _help_text() -> str:
    return (
        "🧠 *Obsidian Manager — Команды*\n\n"
        "📝 Просто напишите текст — бот сам определит действие:\n"
        "• _Задача_ → добавит в проект\n"
        "• _Финансы_ → запишет трату\n"
        "• _Фильм/сериал_ → создаст карточку\n"
        "• _Книга_ → запишет в трекер книг\n"
        "• _Напомни_ → создаст напоминание\n"
        "• _Ссылка_ → сохранит закладку\n"
        "• _Сделал спорт_ → отметит привычку\n"
        "• _Заметка_ → сохранит текст\n"
        "• _Вопрос_ → ответит как ассистент\n\n"
        "🎤 Голосовые распознаются автоматически\n"
        "📸 Фото — анализируются vision LLM\n\n"
        "*Команды:*\n"
        "/search `запрос` — 🔍 Поиск по заметкам\n"
        "/tasks — 📋 Незавершённые задачи\n"
        "/finance — 💰 Финансовая сводка\n"
        "/movies — 🎬 Последние фильмы\n"
        "/books — 📚 Трекер книг\n"
        "/habits — 🔥 Привычки на этой неделе\n"
        "/reminders — ⏰ Предстоящие напоминания\n"
        "/bookmarks — 🔖 Последние закладки\n"
        "/bookmarks `запрос` — 🔍 Поиск закладок\n"
        "/digest — 📋 Дневной дайджест\n"
        "/stats — 📊 Аналитический дашборд за 30 дней\n"
        "/stats `N` — 📊 Аналитический дашборд за N дней\n"
        "/weekly — 📊 Еженедельный дайджест успехов\n"
        "/history — 📜 История действий\n"
        "/undo — ↩️ Отменить последнее\n"
        "/undo `N` — ↩️ Отменить действие #N\n"
        "/help — ❓ Эта справка"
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


# ─── Главный цикл ───────────────────────────────────────────

def main():
    """Long polling → route → confirm → execute → git push."""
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
