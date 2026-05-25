"""
Модуль для обработки фотографий и чеков с помощью Vision LLM в ObsidianManager.
"""
import os
import time
import uuid
import logging

from config import get_vault_path, get_allowed_user_id
from telegram_bot import TelegramBot, TelegramFeedback
from utils.git_sync import git_push
from utils import audit
from utils.file_helpers import get_available_files
from utils.vision import analyze_image, VisionResult
from handlers.callback_handler import store_pending, build_confirm_keyboard

logger = logging.getLogger(__name__)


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
    obsidian_link = f"![[Attachments/{filename}]]"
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
