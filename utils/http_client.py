"""
Единый HTTP-клиент для ObsidianManager.

Обёртка над requests.Session с поддержкой:
1. Автоматических ретраев (urllib3 Retry)
2. Глобальных таймаутов
3. Автоматического проксирования по умолчанию
4. Логирования всех запросов
"""
import logging
import requests
from requests.adapters import HTTPAdapter
from urllib3.util import Retry

from config import get_proxy

logger = logging.getLogger(__name__)

# Глобальная сессия
_session = None


def create_session(retries: int = 3, backoff_factor: float = 0.3, 
                   status_forcelist: tuple = (500, 502, 503, 504)) -> requests.Session:
    """Создаёт requests.Session с авто-ретраями и прокси."""
    session = requests.Session()
    
    # Стратегия повторных попыток при сетевых ошибках или ошибках сервера
    retry_strategy = Retry(
        total=retries,
        backoff_factor=backoff_factor,
        status_forcelist=status_forcelist,
        raise_on_status=False
    )
    adapter = HTTPAdapter(max_retries=retry_strategy)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    
    # Настройка прокси по умолчанию
    proxy = get_proxy()
    if proxy:
        session.proxies.update(proxy)
        logger.debug(f"HTTP Session initialized with proxy: {proxy}")
    else:
        logger.debug("HTTP Session initialized without default proxy")
        
    return session


def get_session() -> requests.Session:
    """Возвращает глобальный экземпляр сессии."""
    global _session
    if _session is None:
        _session = create_session()
    return _session


def get(url: str, **kwargs) -> requests.Response:
    """Выполняет GET-запрос через общую сессию."""
    kwargs.setdefault("timeout", 15)
    session = get_session()
    logger.debug(f"HTTP GET: {url}")
    return session.get(url, **kwargs)


def post(url: str, **kwargs) -> requests.Response:
    """Выполняет POST-запрос через общую сессию."""
    kwargs.setdefault("timeout", 15)
    session = get_session()
    logger.debug(f"HTTP POST: {url}")
    return session.post(url, **kwargs)
