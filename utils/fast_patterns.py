"""
Сверхбыстрый regex-парсинг очевидных команд для обхода обращения к LLM.

Позволяет мгновенно распознавать:
1. Финансы (+500 или -15 с автоопределением категории)
2. Задачи (задача: или todo:)
3. Напоминания (напомни... через/в...)
"""
import re

# Словарь категорий расходов для автоопределения
_EXPENSE_CATEGORIES = {
    "Еда": ["кофе", "чай", "обед", "ужин", "завтрак", "бургер", "пицца", "шаурма", "kfc", "мак", "ресторан", "кафе", "еда", "продукты", "хлеб", "молоко", "яйца", "суши"],
    "Транспорт": ["такси", "автобус", "метро", "поезд", "самолет", "проездной", "заправка", "бензин", "машина", "каршеринг"],
    "Подписки/Софт": ["подписка", "софт", "vpn", "домен", "хостинг", "netflix", "spotify", "youtube premium", "icloud"],
    "Техника": ["телефон", "ноутбук", "наушники", "компьютер", "мышка", "клавиатура", "зарядка", "кабель", "телек"],
    "Спорт/Здоровье": ["спорт", "зал", "тренировка", "аптека", "врач", "лекарства", "таблетки", "витамины", "бассейн", "фитнес"],
    "Хобби/Игры": ["игра", "steam", "кино", "театр", "концерт", "хобби", "книга", "настолка", "playstation", "xbox"],
    "Переводы": ["перевод", "маме", "брату", "сестре", "долг", "сбер", "тинькофф"],
}

# Регулярные выражения для поиска временных фраз
_TIME_PHRASE_PATTERNS = [
    r"через\s+\d+\s+(?:минуту|минуты|минут|мин|часов|часа|час|дней|дня|день|недели|недель|неделю)",
    r"(?:сегодня|завтра|послезавтра)\s+в\s+\d{1,2}[:\.]\d{2}",
    r"\bв\s+\d{1,2}[:\.]\d{2}",
    r"\d{1,2}\s+(?:января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря)\s+в\s+\d{1,2}[:\.]\d{2}"
]


def _guess_category(description: str) -> str:
    """Угадывает категорию расхода на основе описания."""
    desc_lower = description.lower()
    for cat, keywords in _EXPENSE_CATEGORIES.items():
        if any(kw in desc_lower for kw in keywords):
            return cat
    return "Прочее"


def match_fast_patterns(query: str) -> list[dict] | None:
    """
    Пытается разобрать запрос с помощью регулярных выражений.
    Возвращает список действий в стандартном формате или None.
    """
    text = query.strip()
    
    # 1. Финансы (доход/расход)
    # Пример: +500 зарплата, -15 кофе
    fin_match = re.match(r"^([+-])\s*(\d+(?:[.,]\d+)?)\s*(.*)$", text)
    if fin_match:
        sign = fin_match.group(1)
        try:
            amount = float(fin_match.group(2).replace(",", "."))
        except ValueError:
            return None
        
        description = fin_match.group(3).strip()
        
        if sign == "+":
            fin_type = "Доход"
            category = "Прочее"
            if not description:
                description = "Доход"
            reply = f"Записал доход! 💰 +{amount:.2f} BYN ({description}) — отличная работа! 🚀"
        else:
            fin_type = "Расход"
            if not description:
                description = "Расход"
            category = _guess_category(description)
            reply = f"Записал расход! 💸 -{amount:.2f} BYN на {description} (категория: {category}) 🍗"
            
        return [{
            "action": "finance",
            "fin_type": fin_type,
            "category": category,
            "amount": amount,
            "currency": "BYN",
            "counterparty": "",
            "description": description,
            "reply": reply
        }]
        
    # 2. Задача (add_task)
    # Пример: задача: Полить цветы, todo: Сделать уборку
    task_match = re.match(r"^(?:задача|todo|добавить\s+задачу)\s*:\s*(.+)$", text, re.IGNORECASE)
    if task_match:
        task_text = task_match.group(1).strip()
        return [{
            "action": "add_task",
            "task_text": task_text,
            "target_file": "00_Inbox.md",
            "raw_time": None,
            "recurrence": None,
            "tags": [],
            "subtasks": [],
            "reply": f"Добавил задачу в Inbox! 📋 _{task_text}_. Вперёд к целям! 🚀"
        }]
        
    # 3. Напоминание (add_reminder)
    # Пример: напомнить позвонить маме через 2 часа, не забыть купить молоко в 18:00
    rem_match = re.match(r"^(?:напомни|не\s+забыть)\s+(.+)$", text, re.IGNORECASE)
    if rem_match:
        rem_content = rem_match.group(1).strip()
        
        raw_time = "через 1 час"  # Дефолт
        
        for pat in _TIME_PHRASE_PATTERNS:
            m = re.search(pat, rem_content, re.IGNORECASE)
            if m:
                found_time_phrase = m.group(0)
                # Вырезаем временную фразу из текста напоминания
                rem_content = rem_content.replace(found_time_phrase, "").strip()
                # Убираем связки "что", "чтобы" в начале
                rem_content = re.sub(r"^(?:что|о\s+том\s+что|чтобы)\s+", "", rem_content, flags=re.IGNORECASE)
                raw_time = found_time_phrase
                break
                
        rem_content = rem_content.strip(", ").strip()
        if not rem_content:
            rem_content = "Напоминание"
            
        return [{
            "action": "add_reminder",
            "text": rem_content,
            "raw_time": raw_time,
            "reply": f"⏰ Установил напоминание: _{rem_content}_ на *{raw_time}*! Не забуду! 😉"
        }]

    return None
