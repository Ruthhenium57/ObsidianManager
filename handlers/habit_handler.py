"""
Habit Handler — трекер привычек в Obsidian.

Структура хранения: 14_Habits.md
Формат: таблица-матрица дней × привычек (GitHub-style streak)

| Привычка        | Пн | Вт | Ср | Чт | Пт | Сб | Вс | 🔥 |
|----------------|----|----|----|----|----|----|----|-----|
| Спорт          | ✅ |    | ✅ | ✅ |    | ✅ | ✅ | 3  |
| Чтение         | ✅ | ✅ | ✅ |    |    |    |    | 3  |

Поддерживаемые action:
  log_habit     → отметить привычку выполненной (сегодня)
  add_habit     → добавить новую привычку в список

Вспомогательные функции:
  get_habit_stats()  → статистика для /habits
"""
import logging
import os
import re
import time
from datetime import datetime, timedelta

from config import get_vault_path
from handler_registry import register

logger = logging.getLogger(__name__)

_HABITS_FILE = "14_Habits.md"
_HABITS_LIST_FILE = "14_Habits_list.md"

# Дни недели на русском (короткие)
_DAYS_RU = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]


# ─── Список привычек (персистентный) ─────────────────────────

def _load_habits_list() -> list[str]:
    """Загружает список зарегистрированных привычек."""
    vault_path = get_vault_path()
    filepath = os.path.join(vault_path, _HABITS_LIST_FILE)
    if not os.path.exists(filepath):
        return []
    with open(filepath, "r", encoding="utf-8") as f:
        lines = f.readlines()
    return [l.strip().lstrip("- ").strip() for l in lines
            if l.strip().startswith("- ") and l.strip()[2:]]


def _save_habits_list(habits: list[str]):
    vault_path = get_vault_path()
    filepath = os.path.join(vault_path, _HABITS_LIST_FILE)
    with open(filepath, "w", encoding="utf-8") as f:
        f.write("# Список привычек\n\n")
        for h in habits:
            f.write(f"- {h}\n")


def _ensure_habit_exists(habit_name: str) -> list[str]:
    """Добавляет привычку в список если её нет. Возвращает обновлённый список."""
    habits = _load_habits_list()
    normalized = habit_name.strip()
    if normalized not in habits:
        habits.append(normalized)
        _save_habits_list(habits)
    return habits


# ─── Чтение/запись недельной таблицы ─────────────────────────

def _get_week_start() -> datetime:
    """Возвращает начало текущей недели (понедельник 00:00)."""
    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    return today - timedelta(days=today.weekday())


def _build_week_table(habits: list[str],
                      completions: dict[str, set[int]]) -> str:
    """
    Строит Markdown-таблицу недели.

    Args:
        habits: Список названий привычек
        completions: {habit_name: {day_index, ...}} (0=Пн, 6=Вс)
    """
    week_start = _get_week_start()
    today_idx = datetime.now().weekday()

    # Заголовок таблицы
    header = "| Привычка        | " + " | ".join(_DAYS_RU) + " | 🔥 |"
    sep = "|" + "---|" * (len(_DAYS_RU) + 2)

    rows = [header, sep]
    for habit in habits:
        done = completions.get(habit, set())
        # Стрик: сколько дней подряд завершено до сегодня
        streak = 0
        for d in range(today_idx, -1, -1):
            if d in done:
                streak += 1
            else:
                break

        cells = []
        for d in range(7):
            if d > today_idx:
                cells.append("·")   # Будущий день
            elif d in done:
                cells.append("✅")
            else:
                cells.append("  ")
        row = f"| {habit:<15} | " + " | ".join(cells) + f" | {streak} |"
        rows.append(row)

    return "\n".join(rows)


def _parse_existing_completions(content: str, habits: list[str],
                                ) -> dict[str, set[int]]:
    """Парсит уже отмеченные ячейки из существующей таблицы."""
    completions: dict[str, set[int]] = {h: set() for h in habits}

    lines = content.split("\n")
    for line in lines:
        if not line.startswith("|") or "---" in line:
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) < 9:
            continue
        habit_cell = parts[1].strip()
        # Найдём привычку
        matched = next((h for h in habits if h.lower() in habit_cell.lower()), None)
        if not matched:
            continue
        for day_idx in range(7):
            if parts[2 + day_idx].strip() == "✅":
                completions[matched].add(day_idx)

    return completions


def _write_week_table(habits: list[str], completions: dict[str, set[int]]):
    """Перезаписывает недельную таблицу в файл."""
    vault_path = get_vault_path()
    filepath = os.path.join(vault_path, _HABITS_FILE)

    week_start = _get_week_start()
    week_end = week_start + timedelta(days=6)
    week_label = (f"{week_start.strftime('%d.%m')}–"
                  f"{week_end.strftime('%d.%m.%Y')}")

    table = _build_week_table(habits, completions)

    if not os.path.exists(filepath):
        header = f"# 🔥 Привычки\n\n"
    else:
        # Читаем старое содержимое
        with open(filepath, "r", encoding="utf-8") as f:
            old = f.read()

        # Удаляем старый блок текущей недели
        week_section_pattern = rf"## Неделя {re.escape(week_label)}.*?(?=\n## |\Z)"
        old = re.sub(week_section_pattern, "", old, flags=re.DOTALL).rstrip()
        header = old + "\n\n"

    week_block = f"## Неделя {week_label}\n\n{table}\n"

    with open(filepath, "w", encoding="utf-8") as f:
        f.write(header + week_block)


def _log_completion(habit_name: str) -> bool:
    """
    Отмечает привычку выполненной сегодня.
    Возвращает True если успешно.
    """
    habits = _ensure_habit_exists(habit_name)
    today_idx = datetime.now().weekday()

    vault_path = get_vault_path()
    filepath = os.path.join(vault_path, _HABITS_FILE)

    if os.path.exists(filepath):
        with open(filepath, "r", encoding="utf-8") as f:
            content = f.read()
        completions = _parse_existing_completions(content, habits)
    else:
        completions = {h: set() for h in habits}

    completions.setdefault(habit_name, set()).add(today_idx)
    _write_week_table(habits, completions)
    return True


# ─── Handlers ────────────────────────────────────────────────

@register("log_habit")
def handle_log_habit(data: dict, **kwargs) -> tuple[bool, str | None]:
    """
    Отмечает привычку выполненной сегодня.

    LLM-формат:
    {
      "action": "log_habit",
      "habit": "Спорт",
      "reply": "..."
    }
    """
    habit = (data.get("habit") or data.get("title") or
             data.get("task_text") or "").strip()
    if not habit:
        logger.error("log_habit: habit name is empty")
        return False, None

    ok = _log_completion(habit)
    if ok:
        logger.info(f"Habit logged: {habit!r}")
        return True, _HABITS_FILE
    return False, None


@register("add_habit")
def handle_add_habit(data: dict, **kwargs) -> tuple[bool, str | None]:
    """
    Регистрирует новую привычку (добавляет в список).

    LLM-формат:
    {
      "action": "add_habit",
      "habit": "Медитация",
      "reply": "..."
    }
    """
    habit = (data.get("habit") or data.get("title") or "").strip()
    if not habit:
        return False, None

    habits = _load_habits_list()
    if habit in habits:
        logger.info(f"Habit already exists: {habit!r}")
        return True, _HABITS_LIST_FILE

    habits.append(habit)
    _save_habits_list(habits)
    # Обновляем таблицу с новой привычкой
    vault_path = get_vault_path()
    filepath = os.path.join(vault_path, _HABITS_FILE)
    completions = {}
    if os.path.exists(filepath):
        with open(filepath, "r", encoding="utf-8") as f:
            content = f.read()
        completions = _parse_existing_completions(content, habits)
    else:
        completions = {h: set() for h in habits}
    _write_week_table(habits, completions)

    logger.info(f"Habit added: {habit!r}")
    return True, _HABITS_FILE


# ─── Статистика для /habits ──────────────────────────────────

def get_habit_stats() -> str:
    """Возвращает статистику привычек для отображения в Telegram."""
    habits = _load_habits_list()
    if not habits:
        return "🔥 *Привычки*\n\n_Нет зарегистрированных привычек._\n\nДобавь первую: _«Добавь привычку Спорт»_"

    vault_path = get_vault_path()
    filepath = os.path.join(vault_path, _HABITS_FILE)

    if not os.path.exists(filepath):
        habits_list = "\n".join(f"• {h}" for h in habits)
        return f"🔥 *Привычки*\n\n*Список:*\n{habits_list}\n\n_Ещё нет записей на этой неделе._"

    with open(filepath, "r", encoding="utf-8") as f:
        content = f.read()

    completions = _parse_existing_completions(content, habits)
    today_idx = datetime.now().weekday()

    lines = ["🔥 *Привычки — эта неделя:*\n"]
    for habit in habits:
        done = completions.get(habit, set())
        total = len(done)
        streak = 0
        for d in range(today_idx, -1, -1):
            if d in done:
                streak += 1
            else:
                break

        days_done = "".join("✅" if d in done else "·" for d in range(today_idx + 1))
        lines.append(f"• *{habit}*: {days_done} ({total}/{today_idx + 1}д, 🔥{streak})")

    return "\n".join(lines)


def get_streak(habit_name: str) -> int:
    """Возвращает текущую длину стрика для привычки (включая сегодня)."""
    habits = _load_habits_list()
    if habit_name not in habits:
        return 0
    vault_path = get_vault_path()
    filepath = os.path.join(vault_path, _HABITS_FILE)
    if not os.path.exists(filepath):
        return 0
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            content = f.read()
        completions = _parse_existing_completions(content, habits)
    except Exception:
        return 0
        
    done = completions.get(habit_name, set())
    today_idx = datetime.now().weekday()
    streak = 0
    for d in range(today_idx, -1, -1):
        if d in done:
            streak += 1
        else:
            break
    return streak


def get_streak_celebration(habit_name: str) -> str:
    """Возвращает мотивирующую фразу при достижении стрика."""
    streak = get_streak(habit_name)
    if streak == 3:
        return f"🔥 Стрик {streak} дня! Хорошее начало!"
    elif streak == 7:
        return f"🏆 Неделя подряд! Ты машина! ({streak} дн.)"
    elif streak == 14:
        return f"🌟 2 недели непрерывно! Это уже привычка! ({streak} дн.)"
    elif streak == 30:
        return f"👑 МЕСЯЦ! Это настоящая дисциплина! ({streak} дн.)"
    else:
        return f"🔥 Стрик: {streak} дн."


def get_habits_today_status() -> tuple[list[str], list[str]]:
    """
    Возвращает (completed_habits, uncompleted_habits) на сегодняшний день.
    """
    habits = _load_habits_list()
    if not habits:
        return [], []
        
    vault_path = get_vault_path()
    filepath = os.path.join(vault_path, _HABITS_FILE)
    today_idx = datetime.now().weekday()
    
    completed = []
    uncompleted = []
    
    if os.path.exists(filepath):
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                content = f.read()
            completions = _parse_existing_completions(content, habits)
        except Exception:
            completions = {}
    else:
        completions = {}
        
    for h in habits:
        done_days = completions.get(h, set())
        if today_idx in done_days:
            completed.append(h)
        else:
            uncompleted.append(h)
            
    return completed, uncompleted


def send_habits_check_menu(bot, chat_id: int, edit_message_id: int = None):
    """Отправляет меню для быстрой отметки невыполненных привычек."""
    completed, uncompleted = get_habits_today_status()
    
    if not uncompleted:
        text = "🎉 *Все привычки на сегодня выполнены! Ты супер!* 🔥"
        keyboard = {"inline_keyboard": [[{"text": "🏠 Главное меню", "callback_data": "menu:main"}]]}
    else:
        text = "🔥 *Сегодня ещё не отмечено:*\n\nНажмите кнопку, чтобы отметить:"
        keyboard = {"inline_keyboard": []}
        for h in uncompleted:
            keyboard["inline_keyboard"].append([{"text": f"✅ {h}", "callback_data": f"habit_check:{h}"}])
        keyboard["inline_keyboard"].append([{"text": "🏠 Главное меню", "callback_data": "menu:main"}])
        
    if edit_message_id:
        bot.edit_message(chat_id, edit_message_id, text, reply_markup=keyboard)
    else:
        bot.send_message(chat_id, text, reply_markup=keyboard)
