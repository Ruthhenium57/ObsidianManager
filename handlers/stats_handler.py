"""
Stats Handler — генерация аналитического дашборда и еженедельного отчета.
"""
import os
import re
import time
import logging
import sqlite3
from datetime import datetime, date, timedelta

from config import get_vault_path
from utils.file_helpers import get_available_files, full_path
from utils.audit import _DB_PATH

logger = logging.getLogger(__name__)

def parse_finance_records(days_limit: int) -> tuple[float, float, float, float, dict[str, float]]:
    """
    Парсит 01_Finance.md напрямую регулярными выражениями.
    Возвращает (доходы, расходы, дал_в_долг, взял_в_долг, расходы_по_категориям).
    """
    finance_path = os.path.join(get_vault_path(), "01_Finance.md")
    total_income = 0.0
    total_expense = 0.0
    total_lent = 0.0
    total_borrowed = 0.0
    category_expenses = {}

    if not os.path.exists(finance_path):
        return total_income, total_expense, total_lent, total_borrowed, category_expenses

    limit_date = date.today() - timedelta(days=days_limit)

    with open(finance_path, "r", encoding="utf-8") as f:
        for line in f:
            if "#finance" not in line:
                continue
            
            # Извлекаем дату транзакции
            date_match = re.search(r'📅\s*(\d{4}-\d{2}-\d{2})', line)
            if not date_match:
                continue
            
            try:
                tx_date = datetime.strptime(date_match.group(1), "%Y-%m-%d").date()
            except ValueError:
                continue

            if tx_date < limit_date:
                continue

            # Извлекаем byn, type, category
            byn_match = re.search(r'\[byn::\s*([^\]]+)\]', line)
            type_match = re.search(r'\[type::\s*([^\]]+)\]', line)
            category_match = re.search(r'\[category::\s*([^\]]+)\]', line)

            if not byn_match or not type_match:
                continue

            try:
                byn_val = float(byn_match.group(1).strip())
            except ValueError:
                continue

            tx_type = type_match.group(1).strip()
            tx_cat = category_match.group(1).strip() if category_match else "Прочее"

            if tx_type == "Доход":
                total_income += byn_val
            elif tx_type in ("Расход", "Рассрочка", "Подписка"):
                total_expense += byn_val
                category_expenses[tx_cat] = category_expenses.get(tx_cat, 0.0) + byn_val
            elif tx_type == "Дал_в_долг":
                total_lent += byn_val
            elif tx_type == "Взял_в_долг":
                total_borrowed += byn_val

    return total_income, total_expense, total_lent, total_borrowed, category_expenses


def parse_health_records(days_limit: int) -> dict:
    """
    Парсит 05_Health.md для расчета показателей здоровья за период.
    """
    health_path = os.path.join(get_vault_path(), "05_Health.md")
    result = {
        "sleep_hours_list": [],
        "weights_list": [],
        "moods": [],
        "symptoms": set(),
        "avg_sleep": 0.0,
        "weight_start": None,
        "weight_end": None,
        "weight_diff": 0.0
    }

    if not os.path.exists(health_path):
        return result

    limit_date = date.today() - timedelta(days=days_limit)

    with open(health_path, "r", encoding="utf-8") as f:
        for line in f:
            stripped = line.strip()
            if not stripped.startswith("|"):
                continue
            
            parts = [p.strip() for p in stripped.split("|")]
            if len(parts) < 6:
                continue
            
            date_str = parts[1]
            if not re.match(r'^\d{4}-\d{2}-\d{2}$', date_str):
                continue

            try:
                tx_date = datetime.strptime(date_str, "%Y-%m-%d").date()
            except ValueError:
                continue

            if tx_date < limit_date:
                continue

            weight_str = parts[2]
            sleep_str = parts[3]
            mood_str = parts[4]
            symptoms_str = parts[5]

            row_data = {"date": tx_date}

            if weight_str:
                try:
                    row_data["weight"] = float(weight_str)
                except ValueError:
                    pass

            if sleep_str:
                try:
                    row_data["sleep"] = float(sleep_str)
                except ValueError:
                    pass

            if mood_str and mood_str not in ("---", "-"):
                row_data["mood"] = mood_str

            if symptoms_str and symptoms_str not in ("---", "-"):
                row_data["symptoms"] = [s.strip() for s in symptoms_str.split(",") if s.strip()]

            if "sleep" in row_data:
                result["sleep_hours_list"].append(row_data["sleep"])
            if "weight" in row_data:
                result["weights_list"].append((tx_date, row_data["weight"]))
            if "mood" in row_data:
                result["moods"].append(row_data["mood"])
            if "symptoms" in row_data:
                result["symptoms"].update(row_data["symptoms"])

    if result["sleep_hours_list"]:
        result["avg_sleep"] = sum(result["sleep_hours_list"]) / len(result["sleep_hours_list"])

    if result["weights_list"]:
        result["weights_list"].sort(key=lambda x: x[0])
        result["weight_start"] = result["weights_list"][0][1]
        result["weight_end"] = result["weights_list"][-1][1]
        result["weight_diff"] = result["weight_end"] - result["weight_start"]

    return result


def parse_task_stats(days_limit: int) -> tuple[int, int, int]:
    """
    Рассчитывает статистику по задачам в Obsidian.
    Возвращает (активные_сейчас, выполненные_за_период, созданные_за_период_ботом).
    """
    pending_count = 0
    completed_in_period_count = 0
    
    limit_date = date.today() - timedelta(days=days_limit)
    available_files = get_available_files()

    for rel_path in available_files:
        filepath = full_path(rel_path)
        if not os.path.exists(filepath):
            continue
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                for line in f:
                    stripped = line.strip()
                    if stripped.startswith("- [ ]"):
                        pending_count += 1
                    elif stripped.startswith("- [x]"):
                        done_match = re.search(r'✅\s*(\d{4}-\d{2}-\d{2})', stripped)
                        if done_match:
                            try:
                                done_date = datetime.strptime(done_match.group(1), "%Y-%m-%d").date()
                                if done_date >= limit_date:
                                    completed_in_period_count += 1
                            except ValueError:
                                pass
        except Exception as e:
            logger.warning(f"Ошибка парсинга задач в {rel_path}: {e}")

    created_count = 0
    if os.path.exists(_DB_PATH):
        try:
            conn = sqlite3.connect(_DB_PATH)
            cursor = conn.cursor()
            limit_ts = time.time() - (days_limit * 24 * 3600)
            cursor.execute(
                "SELECT COUNT(*) FROM audit_log WHERE action = 'add_task' AND ts >= ? AND undone = 0",
                (limit_ts,)
            )
            created_count = cursor.fetchone()[0]
            conn.close()
        except Exception as e:
            logger.warning(f"Ошибка чтения БД для статистики задач: {e}")

    return pending_count, completed_in_period_count, created_count


def generate_stats_report(days: int) -> tuple[str, str | None]:
    """
    Генерирует премиальный текстовый отчет статистики и круговую диаграмму расходов.
    
    Returns:
        (text_message, chart_image_path_or_none)
    """
    # 1. Финансы
    income, expense, lent, borrowed, category_expenses = parse_finance_records(days)
    balance = (income + borrowed) - (expense + lent)
    sign = "+" if balance >= 0 else ""
    
    # Генерация диаграммы
    chart_path = None
    if category_expenses and expense > 0:
        from utils.charts import generate_expense_pie_chart
        temp_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "temp")
        chart_path = generate_expense_pie_chart(category_expenses, temp_dir)

    # 2. Задачи
    pending, completed, created = parse_task_stats(days)

    # 3. Здоровье
    health = parse_health_records(days)

    period_str = "неделю" if days == 7 else "месяц" if days == 30 else f"{days} дней"
    
    lines = [
        f"📊 *АНАЛИТИЧЕСКИЙ ДАШБОРД* (за {period_str})\n",
        "💰 *Финансы*",
        f"🟢 Доходы: `{income:.2f} BYN`",
        f"🔴 Расходы: `{expense:.2f} BYN`",
    ]
    if lent > 0:
        lines.append(f"🤝 Дано в долг: `{lent:.2f} BYN`")
    if borrowed > 0:
        lines.append(f"💸 Взято в долг: `{borrowed:.2f} BYN`")
        
    lines.append(f"📊 Баланс на руках: `{sign}{balance:.2f} BYN`")

    # Детализация по категориям расходов
    if category_expenses and expense > 0:
        lines.append("\n🛒 *Топ категорий расходов:*")
        sorted_cats = sorted(category_expenses.items(), key=lambda x: x[1], reverse=True)
        for cat, val in sorted_cats[:5]:
            pct = (val / expense) * 100
            lines.append(f"• {cat}: `{val:.2f} BYN` ({pct:.1f}%)")

    lines.extend([
        "\n📋 *Продуктивность*",
        f"📌 Задач в работе (всего): `{pending}`",
        f"✅ Выполнено за период: `{completed}`",
        f"➕ Создано ботом за период: `{created}`",
    ])

    lines.append("\n🏥 *Здоровье и активность*")
    if health["avg_sleep"] > 0:
        lines.append(f"😴 Средний сон: `{health['avg_sleep']:.1f} ч`")
    else:
        lines.append("😴 Средний сон: `нет данных`")

    if health["weight_start"] is not None:
        diff_str = f"{health['weight_diff']:+.1f} кг" if health['weight_diff'] != 0 else "без изменений"
        lines.append(f"⚖️ Вес: `{health['weight_start']:.1f} кг` → `{health['weight_end']:.1f} кг` ({diff_str})")
    else:
        lines.append("⚖️ Вес: `нет данных`")

    if health["symptoms"]:
        lines.append(f"🩺 Жалобы/симптомы: _{', '.join(sorted(health['symptoms']))}_")
    else:
        lines.append("🩺 Жалобы/симптомы: `жалоб нет` 🎉")

    return "\n".join(lines), chart_path


def generate_weekly_report() -> str:
    """
    Генерирует текстовый еженедельный дайджест успехов за последние 7 дней.
    """
    income, expense, lent, borrowed, category_expenses = parse_finance_records(7)
    pending, completed, created = parse_task_stats(7)
    health = parse_health_records(7)
    
    lines = [
        "✨ *ЕЖЕНЕДЕЛЬНЫЙ ДАЙДЖЕСТ УСПЕХОВ* ✨\n",
        "🚀 За последние 7 дней вы проделали отличную работу! Вот сводка ваших показателей:\n",
        "🏆 *Главные достижения:*",
        f"• Закрыто задач: `{completed}`",
        f"• Добавлено новых задач через ассистента: `{created}`",
        f"• В списке 'В работе' сейчас задач: `{pending}`",
    ]

    lines.extend([
        "\n💸 *Финансовый баланс:*",
        f"• Всего потрачено: `{expense:.2f} BYN`",
        f"• Общий доход: `{income:.2f} BYN`",
    ])
    if lent > 0:
        lines.append(f"• Дано в долг: `{lent:.2f} BYN`")
    if borrowed > 0:
        lines.append(f"• Взято в долг: `{borrowed:.2f} BYN`")

    lines.append(f"• Чистый баланс на руках: `{(income + borrowed - expense - lent):+.2f} BYN`")

    if category_expenses and expense > 0:
        sorted_cats = sorted(category_expenses.items(), key=lambda x: x[1], reverse=True)
        top_cat = sorted_cats[0][0]
        lines.append(f"• Больше всего ушло на: *{top_cat}* (`{category_expenses[top_cat]:.2f} BYN`)")

    lines.append("\n🧘 *Здоровье и баланс жизни:*")
    if health["avg_sleep"] > 0:
        sleep_comment = "отличный показатель!" if health["avg_sleep"] >= 7.5 else "стоит спать побольше."
        lines.append(f"• Средняя продолжительность сна: `{health['avg_sleep']:.1f} ч` — {sleep_comment}")
    
    if health["weight_start"] is not None:
        diff_val = health['weight_diff']
        if diff_val < 0:
            lines.append(f"• Изменение веса: `{health['weight_start']:.1f} кг` → `{health['weight_end']:.1f} кг` ({diff_val:.1f} кг) — отличный темп! 📉")
        elif diff_val > 0:
            lines.append(f"• Изменение веса: `{health['weight_start']:.1f} кг` → `{health['weight_end']:.1f} кг` (+{diff_val:.1f} кг) — набор массы! 📈")
        else:
            lines.append(f"• Изменение веса стабильно: `{health['weight_end']:.1f} кг` ⚖️")

    if health["symptoms"]:
        lines.append(f"• Были жалобы на: _{', '.join(sorted(health['symptoms']))}_. Обратите внимание на самочувствие!")
    else:
        lines.append("• За всю неделю вы не зафиксировали ни одной жалобы на здоровье! Так держать! 🎉")

    lines.extend([
        "\n💡 *Совет на следующую неделю:*",
        "Продолжайте записывать свои действия! Систематический учет помогает лучше планировать время и ресурсы."
    ])

    return "\n".join(lines)


def get_stats_keyboard(current_days: int) -> list[list[dict]]:
    """Возвращает клавиатуру для выбора периода статистики."""
    btn_7 = {"text": "✅ Неделя" if current_days == 7 else "📅 Неделя", "callback_data": "stats_period:7"}
    btn_30 = {"text": "✅ Месяц" if current_days == 30 else "📅 Месяц", "callback_data": "stats_period:30"}
    return [[btn_7, btn_30]]


def handle_stats_command(bot, chat_id: int, days: int = 30):
    """
    Обрабатывает команду /stats.
    """
    text, chart_path = generate_stats_report(days)
    keyboard = get_stats_keyboard(days)
    
    if chart_path and os.path.exists(chart_path):
        bot.send_photo(chat_id, chart_path, caption=text, parse_mode="Markdown")
        # Отправляем кнопки отдельным сообщением с текстом фильтра
        bot.send_inline_keyboard(chat_id, "📅 Выберите период для дашборда:", keyboard)
    else:
        bot.send_inline_keyboard(chat_id, text, keyboard)
