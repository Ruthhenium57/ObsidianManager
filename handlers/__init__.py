"""
Handlers package — автоматический импорт для регистрации через @register.

При импорте этого пакета все action-хендлеры регистрируются в handler_registry.
callback_handler — не @register-хендлер, импортируется напрямую из main.py.
"""
# Фаза 1: базовые action-хендлеры
from handlers import task_handler      # noqa: F401
from handlers import finance_handler   # noqa: F401
from handlers import media_handler     # noqa: F401
from handlers import note_handler      # noqa: F401

# Фаза 3: контент-хендлеры
from handlers import reminder_handler  # noqa: F401
from handlers import bookmark_handler  # noqa: F401
from handlers import book_handler      # noqa: F401
from handlers import habit_handler     # noqa: F401
from handlers import health_handler    # noqa: F401
from handlers import stats_handler     # noqa: F401

