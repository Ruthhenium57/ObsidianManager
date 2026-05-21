"""
Reminder Handler — хранение напоминаний в Obsidian + SQLite планировщик.

Структура хранения:
- В vault: файл 11_Reminders.md (Markdown-список)
- В SQLite: таблица reminders (для проверки по таймеру)

Поддерживаемые команды через LLM:
  action = "add_reminder"  → добавить напоминание
  action = "list_reminders" → посмотреть список

Фоновая проверка (вызывается из main.py каждый цикл polling):
  check_due_reminders(bot) → отправляет уведомление если пришло время
"""
import logging
import os
import re
import sqlite3
import time
from datetime import datetime, timedelta

from config import get_vault_path
from handler_registry import register
from utils.file_helpers import get_available_files

logger = logging.getLogger(__name__)

_DB_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "reminders.db")
_REMINDERS_FILE = "11_Reminders.md"


# ─── БД ─────────────────────────────────────────────────────

def init_db():
    """Создаёт таблицу reminders если не существует."""
    with sqlite3.connect(_DB_PATH) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS reminders (
                id       INTEGER PRIMARY KEY AUTOINCREMENT,
                text     TEXT NOT NULL,
                due_ts   REAL NOT NULL,
                done     INTEGER DEFAULT 0,
                created  REAL DEFAULT (strftime('%s', 'now'))
            )
        """)
        conn.commit()


def _add_to_db(text: str, due_ts: float) -> int:
    with sqlite3.connect(_DB_PATH) as conn:
        cur = conn.execute(
            "INSERT INTO reminders (text, due_ts) VALUES (?, ?)",
            (text, due_ts)
        )
        conn.commit()
        return cur.lastrowid


def get_due_reminders() -> list[dict]:
    """Возвращает напоминания, время которых наступило (и они ещё не done)."""
    now = time.time()
    with sqlite3.connect(_DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM reminders WHERE due_ts <= ? AND done = 0 ORDER BY due_ts",
            (now,)
        ).fetchall()
    return [dict(r) for r in rows]


def mark_done(reminder_id: int):
    with sqlite3.connect(_DB_PATH) as conn:
        conn.execute("UPDATE reminders SET done = 1 WHERE id = ?", (reminder_id,))
        conn.commit()


def get_upcoming(limit: int = 10) -> list[dict]:
    """Возвращает предстоящие (незавершённые) напоминания."""
    with sqlite3.connect(_DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM reminders WHERE done = 0 ORDER BY due_ts LIMIT ?",
            (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


# ─── Парсинг времени ─────────────────────────────────────────

_TIME_PATTERNS = [
    # "через 2 часа", "через 30 минут"
    (r"через\s+(\d+)\s+(минут|мин|час|часа|часов|день|дня|дней|неделю|недели|недель)",
     "relative"),
    # "сегодня в 18:00", "завтра в 9:30"
    (r"(сегодня|завтра|послезавтра)\s+в\s+(\d{1,2})[:\.](\d{2})", "day_time"),
    # "в 15:00", "в 9:00"
    (r"в\s+(\d{1,2})[:\.](\d{2})", "time_only"),
    # "21 мая в 10:00"
    (r"(\d{1,2})\s+(января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря)"
     r"\s+в\s+(\d{1,2})[:\.](\d{2})", "date_time"),
]

_MONTHS_RU = {
    "января": 1, "февраля": 2, "марта": 3, "апреля": 4,
    "мая": 5, "июня": 6, "июля": 7, "августа": 8,
    "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12,
}


def parse_due_time(raw_time: str) -> float | None:
    """
    Парсит строку с временем напоминания и возвращает UNIX timestamp.
    Возвращает None если не удалось распознать.
    """
    now = datetime.now()
    text = raw_time.lower().strip()

    for pattern, ptype in _TIME_PATTERNS:
        m = re.search(pattern, text)
        if not m:
            continue

        if ptype == "relative":
            n = int(m.group(1))
            unit = m.group(2)
            if "мин" in unit:
                delta = timedelta(minutes=n)
            elif "час" in unit:
                delta = timedelta(hours=n)
            elif "ден" in unit or "дн" in unit:
                delta = timedelta(days=n)
            elif "недел" in unit:
                delta = timedelta(weeks=n)
            else:
                delta = timedelta(hours=1)
            return (now + delta).timestamp()

        elif ptype == "day_time":
            day_word, h, mn = m.group(1), int(m.group(2)), int(m.group(3))
            day = now.date()
            if day_word == "завтра":
                day = day + timedelta(days=1)
            elif day_word == "послезавтра":
                day = day + timedelta(days=2)
            dt = datetime(day.year, day.month, day.day, h, mn)
            if dt < now:
                dt += timedelta(days=1)
            return dt.timestamp()

        elif ptype == "time_only":
            h, mn = int(m.group(1)), int(m.group(2))
            dt = now.replace(hour=h, minute=mn, second=0, microsecond=0)
            if dt < now:
                dt += timedelta(days=1)
            return dt.timestamp()

        elif ptype == "date_time":
            day_n = int(m.group(1))
            month_n = _MONTHS_RU.get(m.group(2), now.month)
            h, mn = int(m.group(3)), int(m.group(4))
            year = now.year
            dt = datetime(year, month_n, day_n, h, mn)
            if dt < now:
                dt = dt.replace(year=year + 1)
            return dt.timestamp()

    # Fallback: через 1 час
    logger.warning(f"Не удалось распознать время: {raw_time!r}, ставлю +1 час")
    return (now + timedelta(hours=1)).timestamp()


# ─── Запись в vault ──────────────────────────────────────────

def _append_to_vault(text: str, due_dt: datetime):
    """Добавляет напоминание в Markdown-файл vault."""
    vault_path = get_vault_path()
    filepath = os.path.join(vault_path, _REMINDERS_FILE)

    due_str = due_dt.strftime("%Y-%m-%d %H:%M")
    line = f"- [ ] ⏰ {due_str} — {text}\n"

    # Создаём файл с заголовком если не существует
    if not os.path.exists(filepath):
        with open(filepath, "w", encoding="utf-8") as f:
            f.write("# ⏰ Напоминания\n\n")

    with open(filepath, "a", encoding="utf-8") as f:
        f.write(line)


# ─── Handler ─────────────────────────────────────────────────

@register("add_reminder")
def handle_add_reminder(data: dict, **kwargs) -> tuple[bool, str | None]:
    """
    Добавляет напоминание.

    LLM-формат:
    {
      "action": "add_reminder",
      "text": "Позвонить маме",
      "raw_time": "завтра в 18:00",
      "reply": "..."
    }
    """
    text = data.get("text") or data.get("task_text") or data.get("content", "")
    raw_time = data.get("raw_time", "через 1 час")

    if not text:
        logger.error("add_reminder: text is empty")
        return False, None

    due_ts = parse_due_time(raw_time)
    if due_ts is None:
        due_ts = time.time() + 3600

    due_dt = datetime.fromtimestamp(due_ts)
    init_db()
    _add_to_db(text, due_ts)
    _append_to_vault(text, due_dt)

    target = _REMINDERS_FILE
    logger.info(f"Reminder added: {text!r} at {due_dt}")
    return True, target


@register("list_reminders")
def handle_list_reminders(data: dict, **kwargs) -> tuple[bool, str | None]:
    """Форматирует список предстоящих напоминаний (используется для reply)."""
    # Этот handler не пишет в файл, но нужен для dispatch
    return True, None


# ─── Форматирование для /reminders команды ───────────────────

def format_reminders(limit: int = 15) -> str:
    """Возвращает форматированный список предстоящих напоминаний для Telegram."""
    init_db()
    items = get_upcoming(limit)
    if not items:
        return "⏰ *Напоминания*\n\n_Нет активных напоминаний._"

    now = time.time()
    lines = ["⏰ *Предстоящие напоминания:*\n"]
    for item in items:
        dt = datetime.fromtimestamp(item["due_ts"])
        diff = item["due_ts"] - now
        if diff < 0:
            when = "🔴 просрочено"
        elif diff < 3600:
            mins = int(diff / 60)
            when = f"через {mins} мин"
        elif diff < 86400:
            hrs = int(diff / 3600)
            when = f"через {hrs} ч"
        else:
            when = dt.strftime("%d.%m %H:%M")
        lines.append(f"• `#{item['id']}` {dt.strftime('%d.%m %H:%M')} ({when})\n  _{item['text']}_")

    return "\n".join(lines)


# ─── Фоновая проверка (вызывается из main.py) ────────────────

def check_due_reminders(bot, chat_id: int):
    """
    Проверяет просроченные напоминания и отправляет уведомления.
    Вызывать из главного polling-цикла.
    """
    init_db()
    due = get_due_reminders()
    for r in due:
        try:
            bot.send_message(chat_id, f"⏰ *Напоминание!*\n\n_{r['text']}_")
            mark_done(r["id"])
            logger.info(f"Reminder fired: #{r['id']} {r['text']!r}")
        except Exception as e:
            logger.error(f"Failed to send reminder #{r['id']}: {e}")
