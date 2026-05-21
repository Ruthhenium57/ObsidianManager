"""
Bookmark Handler — сохранение ссылок/закладок в Obsidian.

Структура хранения: 12_Bookmarks.md
Формат каждой закладки:
  - [🔖 Заголовок](URL) — #тег1 #тег2
    > Краткое описание (опционально)

Поддерживаемые форматы:
  action = "add_bookmark" → добавить закладку
"""
import logging
import os
import re
import time
from urllib.parse import urlparse

from config import get_vault_path
from handler_registry import register

logger = logging.getLogger(__name__)

_BOOKMARKS_FILE = "12_Bookmarks.md"

# Эмодзи по домену/типу
_DOMAIN_EMOJIS = {
    "github.com": "🐙",
    "youtube.com": "▶️",
    "youtu.be":    "▶️",
    "twitter.com": "🐦",
    "x.com":       "🐦",
    "reddit.com":  "🤖",
    "medium.com":  "📰",
    "habr.com":    "📰",
    "stackoverflow.com": "💡",
    "wikipedia.org": "📖",
    "arxiv.org":   "🔬",
    "huggingface.co": "🤗",
    "openai.com":  "🤖",
    "notion.so":   "📋",
    "figma.com":   "🎨",
    "vercel.app":  "🚀",
    "netlify.app": "🚀",
}


def _get_emoji(url: str) -> str:
    """Возвращает эмодзи по домену URL."""
    try:
        domain = urlparse(url).netloc.lower().replace("www.", "")
        for key, emoji in _DOMAIN_EMOJIS.items():
            if key in domain:
                return emoji
    except Exception:
        pass
    return "🔖"


def _extract_url(text: str) -> str | None:
    """Извлекает первый URL из текста."""
    pattern = r'https?://[^\s<>"{}|\\^`\[\]]+'
    match = re.search(pattern, text)
    return match.group(0) if match else None


def _append_bookmark(url: str, title: str, description: str,
                     tags: list[str], category: str = "") -> str:
    """Добавляет закладку в Markdown-файл."""
    vault_path = get_vault_path()
    filepath = os.path.join(vault_path, _BOOKMARKS_FILE)

    if not os.path.exists(filepath):
        with open(filepath, "w", encoding="utf-8") as f:
            f.write("# 🔖 Закладки\n\n")

    emoji = _get_emoji(url)
    tags_str = " ".join(tags) if tags else ""
    date_str = time.strftime("%Y-%m-%d")

    lines = [f"\n## {category}\n"] if category else []
    lines.append(f"- [{emoji} {title}]({url})")
    if tags_str:
        lines[-1] += f" — {tags_str}"
    if description:
        lines.append(f"  > {description}")
    lines.append(f"  > 📅 {date_str}")

    with open(filepath, "a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    return _BOOKMARKS_FILE


# ─── Handler ─────────────────────────────────────────────────

@register("add_bookmark")
def handle_add_bookmark(data: dict, **kwargs) -> tuple[bool, str | None]:
    """
    Сохраняет закладку.

    LLM-формат:
    {
      "action": "add_bookmark",
      "url": "https://...",
      "title": "Название ссылки",
      "description": "Краткое описание",
      "tags": ["#dev", "#tools"],
      "category": "Инструменты",
      "reply": "..."
    }
    """
    url = data.get("url", "")
    title = data.get("title", "")
    description = data.get("description", "")
    tags = data.get("tags", [])
    category = data.get("category", "")

    # Если url не передан — пробуем вытащить из content или title
    if not url:
        url = _extract_url(data.get("content", "") or title or "")
    if not url:
        logger.error("add_bookmark: no URL found")
        return False, None

    # Если нет заголовка — берём домен
    if not title:
        try:
            parsed = urlparse(url)
            title = parsed.netloc.replace("www.", "") + parsed.path[:40]
        except Exception:
            title = url[:60]

    target = _append_bookmark(url, title, description, tags, category)
    logger.info(f"Bookmark saved: {title!r} → {url}")
    return True, target


# ─── Поиск закладок ──────────────────────────────────────────

def search_bookmarks(query: str) -> str:
    """Ищет закладки по тексту."""
    vault_path = get_vault_path()
    filepath = os.path.join(vault_path, _BOOKMARKS_FILE)

    if not os.path.exists(filepath):
        return "🔖 *Закладки*\n\n_Нет сохранённых закладок._"

    query_lower = query.lower()
    with open(filepath, "r", encoding="utf-8") as f:
        lines = f.readlines()

    results = []
    for i, line in enumerate(lines):
        if query_lower in line.lower() and "http" in line:
            results.append(line.strip())
            # Добавляем следующую строку (описание), если есть
            if i + 1 < len(lines) and lines[i + 1].strip().startswith(">"):
                results.append("  " + lines[i + 1].strip())

    if not results:
        return f"🔖 По запросу _\"{query}\"_ закладки не найдены."

    return f"🔖 *Найдено закладок: {len(results)}*\n\n" + "\n".join(results[:20])


def get_recent_bookmarks(limit: int = 10) -> str:
    """Возвращает последние закладки."""
    vault_path = get_vault_path()
    filepath = os.path.join(vault_path, _BOOKMARKS_FILE)

    if not os.path.exists(filepath):
        return "🔖 *Закладки*\n\n_Нет сохранённых закладок._"

    with open(filepath, "r", encoding="utf-8") as f:
        content = f.read()

    # Ищем строки с URL
    bookmark_lines = [
        ln.strip() for ln in content.split("\n")
        if ln.strip().startswith("- [") and "http" in ln
    ]

    if not bookmark_lines:
        return "🔖 *Закладки*\n\n_Нет сохранённых закладок._"

    recent = bookmark_lines[-limit:][::-1]
    return "🔖 *Последние закладки:*\n\n" + "\n".join(recent)
