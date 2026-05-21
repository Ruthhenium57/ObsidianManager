"""
Аудит-лог всех действий бота.

Хранит историю действий в SQLite для:
- Команды /history — просмотр последних N действий
- Полноценного multi-step undo — отмена любого действия из истории
- Статистики и отладки
"""
import sqlite3
import time
import os
import logging

logger = logging.getLogger(__name__)

_DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "audit.db")


def _get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(_DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    """Инициализирует таблицу аудит-лога (создаёт если не существует)."""
    with _get_conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS audit_log (
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                ts        REAL    NOT NULL,
                action    TEXT    NOT NULL,
                target    TEXT,
                content   TEXT,
                user_msg  TEXT,
                undone    INTEGER NOT NULL DEFAULT 0
            )
        """)
        conn.commit()
    logger.debug("Audit DB initialized")


def log_action(action: str, target: str, content: str, user_msg: str = "") -> int:
    """
    Записывает действие в лог.

    Returns:
        ID новой записи.
    """
    with _get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO audit_log (ts, action, target, content, user_msg) VALUES (?,?,?,?,?)",
            (time.time(), action, target, content, user_msg)
        )
        conn.commit()
        row_id = cur.lastrowid
    logger.info(f"Audit: [{row_id}] {action} -> {target}")
    return row_id


def get_recent(limit: int = 10, include_undone: bool = False) -> list[dict]:
    """
    Возвращает последние N записей аудит-лога.

    Args:
        limit: Максимальное количество записей.
        include_undone: Включать ли уже отменённые действия.
    """
    where = "" if include_undone else "WHERE undone = 0"
    with _get_conn() as conn:
        rows = conn.execute(
            f"SELECT * FROM audit_log {where} ORDER BY id DESC LIMIT ?",
            (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


def get_by_id(row_id: int) -> dict | None:
    """Возвращает запись по ID."""
    with _get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM audit_log WHERE id = ?", (row_id,)
        ).fetchone()
    return dict(row) if row else None


def mark_undone(row_id: int):
    """Помечает запись как отменённую."""
    with _get_conn() as conn:
        conn.execute("UPDATE audit_log SET undone = 1 WHERE id = ?", (row_id,))
        conn.commit()


def perform_undo_by_id(row_id: int) -> str:
    """
    Отменяет действие по ID из аудит-лога.
    Удаляет последнее вхождение content из target файла.

    Returns:
        Строка с результатом (для отправки пользователю).
    """
    from utils.file_helpers import full_path

    record = get_by_id(row_id)
    if not record:
        return f"↩️ _Запись #{row_id} не найдена в истории._"

    if record["undone"]:
        return f"↩️ _Действие #{row_id} уже было отменено._"

    action = record["action"]
    target = record["target"]
    content = (record["content"] or "").strip()

    if action == "add_media":
        # Для медиа — удаляем весь файл Movies/xxx.md
        try:
            fpath = full_path(f"Movies/{target}")
            if os.path.exists(fpath):
                os.remove(fpath)
                mark_undone(row_id)
                return f"↩️ *Отменено:* удалён файл `Movies/{target}`"
            else:
                return f"↩️ _Файл `Movies/{target}` не найден._"
        except Exception as e:
            logger.error(f"Undo add_media error: {e}")
            return f"↩️ _Ошибка удаления: {e}_"

    if not target or not content:
        return f"↩️ _Нет данных для отмены действия #{row_id}._"

    filepath = full_path(target)
    if not os.path.exists(filepath):
        return f"↩️ _Файл `{target}` не найден._"

    try:
        with open(filepath, "r", encoding="utf-8") as f:
            lines = f.readlines()

        removed = False
        if action == "add_task":
            # Находим последнюю задачу, содержащую content
            target_idx = -1
            for i in range(len(lines) - 1, -1, -1):
                line = lines[i]
                if content in line:
                    # Основная задача должна начинаться с "- [" без отступов (или максимум 2 пробела, но не 4 пробела/таб отступа)
                    if line.lstrip().startswith("- [") and not line.startswith("    ") and not line.startswith("\t"):
                        target_idx = i
                        break
            
            if target_idx != -1:
                # Вычисляем сколько строк подряд после target_idx являются подзадачами (отступы)
                remove_count = 1
                while target_idx + remove_count < len(lines):
                    next_line = lines[target_idx + remove_count]
                    if next_line.startswith(" ") or next_line.startswith("\t") or not next_line.strip():
                        remove_count += 1
                    else:
                        break
                
                # Удаляем этот диапазон строк
                del lines[target_idx:target_idx + remove_count]
                removed = True
        else:
            # Стандартная логика для остальных действий
            new_lines = []
            for line in reversed(lines):
                if not removed and content in line.strip():
                    removed = True
                    continue
                new_lines.insert(0, line)
            lines = new_lines

        if removed:
            with open(filepath, "w", encoding="utf-8") as f:
                f.writelines(lines)
            mark_undone(row_id)
            return f"↩️ *Отменено* [#{row_id}]: `{action}` в `{target}`"
        else:
            return f"↩️ _Не найдено содержимое для отмены в `{target}`._"

    except Exception as e:
        logger.error(f"Undo error for #{row_id}: {e}")
        return f"↩️ _Ошибка отмены: {e}_"


def format_history(limit: int = 10) -> str:
    """
    Форматирует последние записи аудит-лога для отправки в Telegram.
    """
    records = get_recent(limit=limit, include_undone=True)
    if not records:
        return "📋 _История действий пуста._"

    action_emojis = {
        "add_task": "📝",
        "finance": "💰",
        "add_media": "🎬",
        "write_to_file": "📄",
        "ask_llm": "💬",
    }

    lines = ["📋 *История последних действий:*\n"]
    for r in records:
        ts = time.strftime("%d.%m %H:%M", time.localtime(r["ts"]))
        emoji = action_emojis.get(r["action"], "⚙️")
        target = r["target"] or "—"
        status = "~~" if r["undone"] else ""  # зачёркнутый если отменён
        lines.append(
            f"{status}[#{r['id']}] {emoji} `{r['action']}` → `{target}` _{ts}_{status}"
        )

    lines.append(f"\n_Используй /undo <номер> для отмены конкретного действия_")
    return "\n".join(lines)
