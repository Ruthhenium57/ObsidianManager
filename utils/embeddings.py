"""
RAG Search — семантический поиск по vault Obsidian.

Реализация: TF-IDF поверх Markdown-файлов (без внешних зависимостей).
Не требует GPU, API-ключей или векторной БД — работает локально.

Алгоритм:
  1. При первом запросе — индексирует все .md файлы (кэш в памяти)
  2. Query → TF-IDF → топ-K файлов → возвращает релевантные фрагменты

Используется в ask_llm для добавления контекста из vault в промпт.
"""
import logging
import math
import os
import re
import time
from collections import Counter, defaultdict

from config import get_vault_path

logger = logging.getLogger(__name__)

# Кэш индекса
_index: dict | None = None
_index_built_at: float = 0
_INDEX_TTL = 300  # Переиндексировать каждые 5 минут


# ─── Токенизация ─────────────────────────────────────────────

def _tokenize(text: str) -> list[str]:
    """Разбивает текст на токены (слова), нижний регистр, без стоп-слов."""
    _STOPWORDS = {
        # Русские
        'и','в','на','с','по','к','до','из','за','от','при','под','над',
        'что','как','это','так','не','но','а','или','же','бы','то',
        'все','был','была','было','были','есть','нет','уже','ещё',
        # Английские
        'the','a','an','in','on','at','to','of','and','or','is','are',
        'was','were','has','have','had','it','its','this','that','for',
        'with','as','be','been','being','by','from','but','not','also',
    }
    words = re.findall(r'\b[а-яёa-z][а-яёa-z]{2,}\b', text.lower())
    return [w for w in words if w not in _STOPWORDS]


# ─── Индексирование ──────────────────────────────────────────

def _build_index() -> dict:
    """
    Строит TF-IDF индекс по всем .md файлам в vault.

    Returns:
        {
          "docs": {filename: {"tokens": [...], "content": "...", "mtime": float}},
          "idf":  {term: idf_score},
          "built_at": timestamp,
        }
    """
    vault_path = get_vault_path()
    docs = {}

    for root, _, files in os.walk(vault_path):
        # Пропускаем скрытые директории и Attachments
        if any(part.startswith('.') or part == 'Attachments'
               for part in root.split(os.sep)):
            continue
        for fname in files:
            if not fname.endswith('.md'):
                continue
            fpath = os.path.join(root, fname)
            rel   = os.path.relpath(fpath, vault_path)
            try:
                mtime = os.path.getmtime(fpath)
                with open(fpath, 'r', encoding='utf-8', errors='ignore') as f:
                    content = f.read()
                tokens = _tokenize(content)
                docs[rel] = {
                    "tokens":  tokens,
                    "content": content,
                    "mtime":   mtime,
                }
            except Exception as e:
                logger.warning(f"Failed to index {fname}: {e}")

    # IDF: log(N / df)
    N = len(docs)
    df: dict[str, int] = defaultdict(int)
    for doc in docs.values():
        for term in set(doc["tokens"]):
            df[term] += 1

    idf = {term: math.log((N + 1) / (count + 1)) + 1
           for term, count in df.items()}

    logger.info(f"RAG index built: {N} documents, {len(idf)} unique terms")
    return {"docs": docs, "idf": idf, "built_at": time.time()}


def _get_index() -> dict:
    """Возвращает актуальный индекс (перестраивает если устарел)."""
    global _index, _index_built_at
    now = time.time()
    if _index is None or now - _index_built_at > _INDEX_TTL:
        _index = _build_index()
        _index_built_at = now
    return _index


def invalidate_index():
    """Принудительно сбрасывает кэш (вызвать после записи в vault)."""
    global _index
    _index = None
    logger.debug("RAG index invalidated")


# ─── TF-IDF поиск ────────────────────────────────────────────

def _tfidf_score(query_tokens: list[str], doc_tokens: list[str],
                 idf: dict[str, float]) -> float:
    """Считает TF-IDF score для документа относительно запроса."""
    if not doc_tokens:
        return 0.0
    tf = Counter(doc_tokens)
    doc_len = len(doc_tokens)
    score = 0.0
    for token in query_tokens:
        if token in tf:
            term_tf = tf[token] / doc_len
            term_idf = idf.get(token, 1.0)
            score += term_tf * term_idf
    return score


# ─── Public API ──────────────────────────────────────────────

def search(query: str, top_k: int = 5, min_score: float = 0.001) -> list[dict]:
    """
    Ищет релевантные документы в vault по запросу.

    Args:
        query:     Поисковый запрос (естественный язык)
        top_k:     Максимальное количество результатов
        min_score: Минимальный TF-IDF score для включения

    Returns:
        Список словарей: [{"file": "path.md", "score": 0.05, "snippet": "..."}]
    """
    idx = _get_index()
    query_tokens = _tokenize(query)
    if not query_tokens:
        return []

    scores = []
    for fname, doc in idx["docs"].items():
        score = _tfidf_score(query_tokens, doc["tokens"], idx["idf"])
        if score >= min_score:
            scores.append((fname, score, doc["content"]))

    scores.sort(key=lambda x: x[1], reverse=True)
    results = []
    for fname, score, content in scores[:top_k]:
        snippet = _extract_snippet(content, query_tokens)
        results.append({
            "file":    fname,
            "score":   round(score, 4),
            "snippet": snippet,
        })

    return results


def get_context_for_query(query: str, max_chars: int = 3000) -> str:
    """
    Строит строку контекста из vault для передачи в LLM.

    Args:
        query:     Вопрос пользователя
        max_chars: Максимальный размер контекста в символах

    Returns:
        Отформатированный контекст с релевантными фрагментами.
    """
    results = search(query, top_k=4)
    if not results:
        return ""

    parts = ["--- Контекст из базы знаний ---"]
    total_chars = 0
    for r in results:
        block = f"\n[{r['file']}]\n{r['snippet']}"
        if total_chars + len(block) > max_chars:
            break
        parts.append(block)
        total_chars += len(block)

    return "\n".join(parts) if len(parts) > 1 else ""


def format_search_results(query: str, results: list[dict]) -> str:
    """Форматирует результаты поиска для Telegram."""
    if not results:
        return f"🔍 По запросу _\"{query}\"_ ничего не найдено."

    lines = [f"🔍 *Результаты: \"{query}\"* ({len(results)} файлов)\n"]
    for i, r in enumerate(results, 1):
        fname = os.path.basename(r["file"])
        score_bar = "█" * min(5, max(1, int(r["score"] * 50)))
        lines.append(f"{i}. 📄 `{fname}` {score_bar}")
        if r["snippet"]:
            snippet = r["snippet"][:120].replace("\n", " ")
            lines.append(f"   _{snippet}..._")

    return "\n".join(lines)


# ─── Snippet Extraction ──────────────────────────────────────

def _extract_snippet(content: str, query_tokens: list[str],
                     window: int = 200) -> str:
    """
    Извлекает релевантный фрагмент из документа.
    Находит позицию первого совпадения токена и берёт window символов вокруг.
    """
    content_lower = content.lower()
    best_pos = -1
    best_count = 0

    # Ищем позицию с максимальным количеством совпадений в окне
    for i in range(0, len(content), window // 2):
        window_text = content_lower[i: i + window]
        count = sum(1 for t in query_tokens if t in window_text)
        if count > best_count:
            best_count = count
            best_pos = i

    if best_pos == -1:
        return content[:window].strip()

    start = max(0, best_pos)
    end   = min(len(content), start + window)
    snippet = content[start:end].strip()

    # Убираем Markdown-разметку для чистоты
    snippet = re.sub(r'#{1,6}\s', '', snippet)
    snippet = re.sub(r'\*{1,2}([^*]+)\*{1,2}', r'\1', snippet)
    snippet = re.sub(r'!\[\[.*?\]\]', '[изображение]', snippet)
    snippet = re.sub(r'\[\[([^\]]+)\]\]', r'\1', snippet)

    return snippet
