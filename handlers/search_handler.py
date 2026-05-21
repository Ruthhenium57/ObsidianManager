"""
Обработчик поиска по vault (/search).
"""
import logging

from utils.file_helpers import search_vault

logger = logging.getLogger(__name__)


def handle_search(query: str) -> str:
    """
    Полнотекстовый поиск по vault. Возвращает форматированный результат.
    """
    if not query or len(query.strip()) < 2:
        return "❌ Укажите поисковый запрос (минимум 2 символа).\nПример: `/search финансы`"

    results = search_vault(query.strip(), max_results=7)

    if not results:
        return f"🔍 По запросу *\"{query}\"* ничего не найдено."

    lines = [f"🔍 *Результаты поиска:* \"{query}\"\n"]
    for i, r in enumerate(results, 1):
        lines.append(f"{i}. 📄 `{r['file']}` (стр. {r['line']})")
        lines.append(f"   _{r['context']}_\n")

    return "\n".join(lines)
