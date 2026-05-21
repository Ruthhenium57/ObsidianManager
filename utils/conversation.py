"""
Conversation Context — хранение истории разговора в памяти.

Бот помнит последние N сообщений в рамках текущей сессии (in-memory).
Используется для:
  - передачи контекста в ask_llm (бот "помнит" предыдущий ответ)
  - улучшения маршрутизации: "продолжи это" / "то же самое, но для..."

Архитектура:
  - ConversationBuffer — per-chat кольцевой буфер сообщений
  - get_context_messages() → список для OpenAI messages
  - add_message() → добавить в буфер (role: user/assistant)
  - clear() → очистить историю чата
"""
import time
import logging
from collections import deque

logger = logging.getLogger(__name__)

# Максимальное количество обменов (1 обмен = 1 user + 1 assistant)
_MAX_TURNS = 6          # 6 обменов = 12 сообщений
_SESSION_TTL = 1800     # Сессия сбрасывается через 30 минут неактивности

# {chat_id: ConversationBuffer}
_buffers: dict[int, "ConversationBuffer"] = {}


class ConversationBuffer:
    """Кольцевой буфер сообщений для одного чата."""

    def __init__(self, max_turns: int = _MAX_TURNS):
        self.max_messages = max_turns * 2  # user + assistant
        self._messages: deque[dict] = deque(maxlen=self.max_messages)
        self._last_activity: float = time.time()

    def add(self, role: str, content: str):
        """Добавляет сообщение. role: 'user' | 'assistant'"""
        self._messages.append({
            "role": role,
            "content": content[:2000],  # Обрезаем очень длинные ответы
        })
        self._last_activity = time.time()

    def get_messages(self) -> list[dict]:
        """Возвращает историю в формате OpenAI messages."""
        return list(self._messages)

    def is_expired(self) -> bool:
        return time.time() - self._last_activity > _SESSION_TTL

    def clear(self):
        self._messages.clear()

    def __len__(self):
        return len(self._messages)


# ─── Public API ──────────────────────────────────────────────

def get_buffer(chat_id: int) -> ConversationBuffer:
    """Возвращает буфер для чата (создаёт если нет)."""
    buf = _buffers.get(chat_id)
    if buf is None or buf.is_expired():
        buf = ConversationBuffer()
        _buffers[chat_id] = buf
        if buf is not None:
            logger.debug(f"New conversation session for chat {chat_id}")
    return buf


def add_user_message(chat_id: int, text: str):
    """Записывает сообщение пользователя в историю."""
    get_buffer(chat_id).add("user", text)


def add_assistant_message(chat_id: int, text: str):
    """Записывает ответ ассистента в историю."""
    get_buffer(chat_id).add("assistant", text)


def get_context_messages(chat_id: int) -> list[dict]:
    """
    Возвращает историю разговора для передачи в LLM.
    Формат: [{"role": "user", "content": "..."}, ...]
    """
    return get_buffer(chat_id).get_messages()


def clear_history(chat_id: int):
    """Очищает историю разговора для чата."""
    if chat_id in _buffers:
        _buffers[chat_id].clear()
        logger.info(f"Conversation cleared for chat {chat_id}")


def has_context(chat_id: int) -> bool:
    """Есть ли история разговора для этого чата."""
    buf = _buffers.get(chat_id)
    return buf is not None and len(buf) > 0 and not buf.is_expired()


def cleanup_expired():
    """Очищает устаревшие сессии (вызывать периодически)."""
    expired = [cid for cid, buf in _buffers.items() if buf.is_expired()]
    for cid in expired:
        del _buffers[cid]
    if expired:
        logger.debug(f"Cleared {len(expired)} expired conversation sessions")
