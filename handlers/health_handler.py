"""
Health Handler — трекер показателей здоровья (вес, сон, настроение, симптомы).
Все замеры записываются в единый лог-файл 05_Health.md в виде Markdown-таблицы.
При повторной записи за тот же день данные объединяются.
"""
import os
import re
import logging
from datetime import datetime
import dateparser

from config import get_vault_path
from handler_registry import register
from utils.file_helpers import full_path, append_to_file

logger = logging.getLogger(__name__)

_HEALTH_FILE = "05_Health.md"

def _get_health_filepath() -> str:
    return os.path.join(get_vault_path(), _HEALTH_FILE)


def _ensure_health_file_exists(filepath: str):
    """Создаёт файл здоровья с заголовком и структурой таблицы, если его нет."""
    if not os.path.exists(filepath):
        header = (
            "# 🏥 Здоровье и Самочувствие\n\n"
            "description: \"Лог физических показателей и симптомов\"\n\n"
            "| Дата | Вес (кг) | Сон (ч) | Настроение | Симптомы / Жалобы |\n"
            "|---|---|---|---|---|\n"
        )
        os.makedirs(os.path.dirname(filepath), exist_ok=True)
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(header)
        logger.info(f"Создан новый лог здоровья: {filepath}")


def _parse_target_date(raw_time: str | None) -> str:
    """Парсит дату замера, по умолчанию возвращает сегодняшний день YYYY-MM-DD."""
    if not raw_time:
        return datetime.now().strftime("%Y-%m-%d")
    
    try:
        parsed = dateparser.parse(
            raw_time,
            languages=["ru"],
            settings={"PREFER_DATES_FROM": "past"}
        )
        if parsed:
            return parsed.strftime("%Y-%m-%d")
    except Exception as e:
        logger.warning(f"Не удалось распарсить дату '{raw_time}': {e}")
        
    return datetime.now().strftime("%Y-%m-%d")


@register("track_health")
def handle_track_health(data: dict, **kwargs) -> tuple[bool, str | None]:
    """
    Обрабатывает добавление/обновление показателей здоровья.
    
    LLM payload:
    {
      "action": "track_health",
      "weight": 75.2,
      "sleep_hours": 7.5,
      "mood": "отлично",
      "symptoms": ["насморк", "чихание"],
      "raw_time": "вчера",
      "reply": "..."
    }
    """
    filepath = _get_health_filepath()
    _ensure_health_file_exists(filepath)
    
    date_str = _parse_target_date(data.get("raw_time"))
    
    # Подготавливаем новые значения для записи
    new_weight = f"{data.get('weight')}" if data.get("weight") is not None else ""
    new_sleep = f"{data.get('sleep_hours')}" if data.get("sleep_hours") is not None else ""
    new_mood = (data.get("mood") or "").strip()
    
    symptoms_list = data.get("symptoms", [])
    if isinstance(symptoms_list, list):
        new_symptoms = ", ".join(s.strip() for s in symptoms_list if s.strip())
    else:
        new_symptoms = str(symptoms_list).strip()
        
    # Читаем файл и ищем запись за этот день
    with open(filepath, "r", encoding="utf-8") as f:
        lines = f.readlines()
        
    found_idx = -1
    for idx, line in enumerate(lines):
        if line.strip().startswith("|") and date_str in line:
            # Нашли строку с нужной датой
            found_idx = idx
            break
            
    if found_idx != -1:
        # Мержим со старой строкой
        old_line = lines[found_idx]
        parts = [p.strip() for p in old_line.split("|")]
        
        if len(parts) >= 6:
            old_weight = parts[2].strip()
            old_sleep = parts[3].strip()
            old_mood = parts[4].strip()
            old_symptoms = parts[5].strip()
            
            merged_weight = new_weight if new_weight else old_weight
            merged_sleep = new_sleep if new_sleep else old_sleep
            merged_mood = new_mood if new_mood else old_mood
            
            if new_symptoms:
                old_syms = [s.strip() for s in old_symptoms.split(",") if s.strip()]
                new_syms = [s.strip() for s in new_symptoms.split(",") if s.strip()]
                merged_syms_list = list(dict.fromkeys(old_syms + new_syms))
                merged_symptoms = ", ".join(merged_syms_list)
            else:
                merged_symptoms = old_symptoms
                
            # Собираем строку обратно
            new_line = f"| {date_str} | {merged_weight} | {merged_sleep} | {merged_mood} | {merged_symptoms} |\n"
            lines[found_idx] = new_line
            logger.info(f"Обновлена запись здоровья за {date_str}")
        else:
            # Если строка повреждена, просто перезаписываем новой
            new_line = f"| {date_str} | {new_weight} | {new_sleep} | {new_mood} | {new_symptoms} |\n"
            lines[found_idx] = new_line
    else:
        # Строка не найдена, добавляем новую
        new_line = f"| {date_str} | {new_weight} | {new_sleep} | {new_mood} | {new_symptoms} |\n"
        # Находим конец файла
        if lines and not lines[-1].endswith("\n"):
            lines[-1] = lines[-1] + "\n"
        lines.append(new_line)
        logger.info(f"Добавлена новая запись здоровья за {date_str}")
        
    # Записываем обратно в файл
    try:
        with open(filepath, "w", encoding="utf-8") as f:
            f.writelines(lines)
        return True, _HEALTH_FILE
    except Exception as e:
        logger.error(f"Не удалось сохранить лог здоровья: {e}")
        return False, None


def get_health_menu(bot, chat_id: int, edit_message_id: int = None):
    """Отправляет меню здоровья и самочувствия с быстрыми кнопками настроения."""
    text = (
        "🏥 *Здоровье и Самочувствие*\n\n"
        "Как вы чувствуете себя сегодня? Выберите настроение для быстрой фиксации:"
    )
    keyboard = {
        "inline_keyboard": [
            [
                {"text": "😊 Отлично", "callback_data": "mood:excelent"},
                {"text": "😐 Нормально", "callback_data": "mood:good"}
            ],
            [
                {"text": "😴 Устал", "callback_data": "mood:tired"},
                {"text": "😰 Плохо", "callback_data": "mood:bad"}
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


def log_mood_today(mood_text: str) -> bool:
    """Записывает настроение за сегодняшний день в 05_Health.md."""
    ok, _ = handle_track_health({"mood": mood_text})
    return ok
