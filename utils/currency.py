"""
Конвертация валют через API Национального банка Республики Беларусь.
"""
import requests
import logging

logger = logging.getLogger(__name__)

_cache: dict[str, float] = {}


def get_byn_rate(currency_code: str) -> float:
    """
    Получает курс валюты к BYN через API НБРБ.
    Кэширует результаты на время сессии.
    """
    currency = currency_code.upper().strip()

    if currency == "BYN":
        return 1.0

    if currency in _cache:
        return _cache[currency]

    try:
        from utils import http_client
        url = f"https://api.nbrb.by/exrates/rates/{currency}?parammode=2"
        res = http_client.get(url, timeout=5)
        res.raise_for_status()
        data = res.json()
        rate = data.get("Cur_OfficialRate", 1.0) / data.get("Cur_Scale", 1)
        _cache[currency] = rate
        logger.info(f"Курс {currency}/BYN: {rate}")
        return rate
    except Exception as e:
        logger.warning(f"Ошибка NBRB API для {currency}: {e}. Используем 1:1")
        return 1.0


def convert_to_byn(amount: float, currency: str) -> float:
    """Конвертирует сумму в BYN."""
    rate = get_byn_rate(currency)
    return round(amount * rate, 2)
