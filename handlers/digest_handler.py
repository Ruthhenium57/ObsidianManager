"""
Обработчик дневного дайджеста: сводка задач и финансов.
"""
import time
import logging

from utils.file_helpers import get_recent_tasks, get_recent_finance, get_recent_movies

logger = logging.getLogger(__name__)


def generate_daily_digest() -> str:
    """Генерирует утреннюю сводку: задачи + финансы + кино."""
    today = time.strftime("%Y-%m-%d")
    weekday = time.strftime("%A")

    lines = [f"📋 *Дайджест на {today}*\n"]

    # --- Задачи ---
    tasks = get_recent_tasks(limit=10)
    if tasks:
        lines.append("*📌 Незавершённые задачи:*")
        for t in tasks:
            lines.append(t)
        lines.append("")
    else:
        lines.append("✅ _Нет незавершённых задач!_\n")

    # --- Финансы ---
    records = get_recent_finance(limit=50)
    if records:
        total_expense = 0.0
        today_expense = 0.0

        for r in records:
            try:
                byn = float(r.get("byn", 0))
                ftype = r.get("type", "")
                if ftype == "Расход":
                    total_expense += byn
            except (ValueError, TypeError):
                continue

        lines.append(f"*💰 Расходы (всего):* {total_expense:.2f} BYN\n")

    # --- Последние фильмы ---
    movies = get_recent_movies(limit=3)
    if movies:
        lines.append("*🎬 Недавно просмотрено:*")
        for m in movies:
            lines.append(f"  • {m['title']} ({m['year']}) — ⭐ {m['rating']}/10")
        lines.append("")

    lines.append("_Хорошего дня! 🚀_")
    return "\n".join(lines)


def generate_tasks_summary() -> str:
    """Генерирует сводку задач для команды /tasks."""
    tasks = get_recent_tasks(limit=15)

    if not tasks:
        return "✅ *Все задачи выполнены!*\n_Нет незавершённых задач._"

    lines = ["📋 *Незавершённые задачи:*\n"]
    for t in tasks:
        lines.append(t)

    lines.append(f"\n_Всего: {len(tasks)} задач(и)_")
    return "\n".join(lines)


def generate_movies_summary() -> str:
    """Генерирует сводку последних фильмов для команды /movies."""
    movies = get_recent_movies(limit=5)

    if not movies:
        return "🎬 _Пока нет просмотренных фильмов._"

    lines = ["🎬 *Последние фильмы:*\n"]
    for i, m in enumerate(movies, 1):
        lines.append(f"{i}. *{m['title']}* ({m['year']}) — ⭐ {m['rating']}/10")

    return "\n".join(lines)
