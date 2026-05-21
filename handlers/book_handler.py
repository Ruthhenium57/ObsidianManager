"""
Book Handler — трекер прочитанных/читаемых книг в Obsidian.

Структура хранения: 13_Books.md
Каждая книга — отдельный Markdown-блок с метаданными:

## 📖 Название книги
- **Автор**: Имя Фамилия
- **Статус**: Читаю / Прочитано / В планах / Брошено
- **Рейтинг**: ⭐⭐⭐⭐ (8/10)
- **Дата**: 2025-05-21
- **Жанр**: #Нonfiction #Психология
> Краткий отзыв/заметки

---

Поддерживаемые action:
  add_book    → добавить книгу
"""
import logging
import os
import time

from config import get_vault_path
from handler_registry import register

logger = logging.getLogger(__name__)

_BOOKS_FILE = "13_Books.md"

_STATUS_EMOJI = {
    "читаю":     "📖",
    "прочитано": "✅",
    "в планах":  "📌",
    "брошено":   "❌",
    "пауза":     "⏸️",
}

_RATING_STARS = {
    1: "⭐",
    2: "⭐⭐",
    3: "⭐⭐⭐",
    4: "⭐⭐⭐⭐",
    5: "⭐⭐⭐⭐⭐",
    6: "⭐⭐⭐⭐⭐⭐",
    7: "⭐⭐⭐⭐⭐⭐⭐",
    8: "⭐⭐⭐⭐⭐⭐⭐⭐",
    9: "⭐⭐⭐⭐⭐⭐⭐⭐⭐",
    10: "⭐⭐⭐⭐⭐⭐⭐⭐⭐⭐",
}


def _normalize_status(raw: str) -> str:
    """Нормализует статус книги к одному из стандартных значений."""
    raw_lower = raw.lower().strip()
    for key in _STATUS_EMOJI:
        if key in raw_lower:
            return key.capitalize()
    # Алиасы
    aliases = {
        "finish": "Прочитано", "done": "Прочитано", "completed": "Прочитано",
        "reading": "Читаю", "current": "Читаю",
        "want": "В планах", "plan": "В планах",
        "drop": "Брошено", "abandoned": "Брошено",
    }
    for alias, status in aliases.items():
        if alias in raw_lower:
            return status
    return "В планах"  # default


def _build_book_block(title: str, author: str, status: str,
                      rating: int, review: str, tags: list[str],
                      genre: str = "") -> str:
    """Генерирует Markdown-блок для книги."""
    date_str = time.strftime("%Y-%m-%d")
    status_emoji = _STATUS_EMOJI.get(status.lower(), "📌")
    stars = _RATING_STARS.get(max(0, min(10, rating)), "") if rating > 0 else ""

    tag_parts = list(tags)
    if genre and f"#{genre}" not in tag_parts:
        tag_parts.insert(0, f"#{genre.replace(' ', '_')}")
    tags_str = " ".join(tag_parts)

    lines = [
        f"\n## {status_emoji} {title}",
        f"- **Автор**: {author or 'Неизвестен'}",
        f"- **Статус**: {status}",
    ]
    if stars:
        lines.append(f"- **Рейтинг**: {stars} ({rating}/10)")
    lines.append(f"- **Дата**: {date_str}")
    if tags_str:
        lines.append(f"- **Теги**: {tags_str}")
    if review:
        lines.append(f"\n> {review}")
    lines.append("\n---")

    return "\n".join(lines)


def _append_book(title: str, author: str, status: str,
                 rating: int, review: str, tags: list[str], genre: str) -> str:
    """Добавляет книгу в Markdown-файл."""
    vault_path = get_vault_path()
    filepath = os.path.join(vault_path, _BOOKS_FILE)

    if not os.path.exists(filepath):
        with open(filepath, "w", encoding="utf-8") as f:
            f.write("# 📚 Книги\n\n")

    block = _build_book_block(title, author, status, rating, review, tags, genre)
    with open(filepath, "a", encoding="utf-8") as f:
        f.write(block + "\n")

    return _BOOKS_FILE


# ─── Handler ─────────────────────────────────────────────────

@register("add_book")
def handle_add_book(data: dict, **kwargs) -> tuple[bool, str | None]:
    """
    Добавляет книгу в трекер.

    LLM-формат:
    {
      "action": "add_book",
      "title": "Название книги",
      "author": "Автор",
      "status": "Прочитано | Читаю | В планах | Брошено",
      "rating": 8,
      "review": "Краткие впечатления",
      "genre": "Психология",
      "tags": ["#Nonfiction", "#Психология"],
      "reply": "..."
    }
    """
    title  = data.get("title", "").strip()
    author = data.get("author", "").strip()
    raw_status = data.get("status", "В планах")
    rating = int(data.get("rating", 0))
    review = data.get("review", "").strip()
    tags   = data.get("tags", [])
    genre  = data.get("genre", "").strip()

    if not title:
        logger.error("add_book: title is empty")
        return False, None

    status = _normalize_status(raw_status)
    target = _append_book(title, author, status, rating, review, tags, genre)
    logger.info(f"Book added: {title!r} by {author!r}, status={status}, rating={rating}")
    return True, target


# ─── Сводка для команд ───────────────────────────────────────

def get_books_summary(status_filter: str | None = None) -> str:
    """Возвращает список книг из vault, опционально фильтруя по статусу."""
    vault_path = get_vault_path()
    filepath = os.path.join(vault_path, _BOOKS_FILE)

    if not os.path.exists(filepath):
        return "📚 *Книги*\n\n_Нет записей._"

    with open(filepath, "r", encoding="utf-8") as f:
        content = f.read()

    # Ищем блоки ## с книгами
    blocks = []
    current = []
    for line in content.split("\n"):
        if line.startswith("## "):
            if current:
                blocks.append("\n".join(current))
            current = [line]
        elif current:
            current.append(line)
    if current:
        blocks.append("\n".join(current))

    if status_filter:
        blocks = [b for b in blocks if status_filter.lower() in b.lower()]

    if not blocks:
        flt = f" со статусом «{status_filter}»" if status_filter else ""
        return f"📚 *Книги{flt}*\n\n_Нет записей._"

    # Возвращаем компактные строки
    lines = [f"📚 *Книги ({len(blocks)} шт.)*\n"]
    for b in blocks[-15:]:  # последние 15
        first_line = b.split("\n")[0].strip()  # ## 📖 Название
        # Извлекаем статус
        status_line = next((l for l in b.split("\n") if "**Статус**" in l), "")
        rating_line = next((l for l in b.split("\n") if "**Рейтинг**" in l), "")
        rating_part = ""
        if rating_line:
            m_rating = rating_line.split("(")
            if len(m_rating) > 1:
                rating_part = " " + m_rating[0].split(": ")[-1].strip()[:10]
        status_part = status_line.split(": ")[-1].strip() if status_line else ""
        lines.append(f"{first_line[3:]} — {status_part}{rating_part}".strip())

    return "\n".join(lines)
