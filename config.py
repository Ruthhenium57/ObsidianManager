"""
Загрузка и валидация конфигурации.

Секреты загружаются из .env файла (через python-dotenv).
Несекретные настройки — из config.json.
"""
import json
import os
import sys

from dotenv import load_dotenv

# Загружаем .env файл
_ENV_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
load_dotenv(_ENV_PATH)

_CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
_config = None


def load_config(path: str | None = None) -> dict:
    """Загружает конфигурацию из JSON-файла. Кэширует после первого вызова."""
    global _config
    if _config is not None:
        return _config

    config_path = path or _CONFIG_PATH
    if not os.path.exists(config_path):
        print(f"[FATAL] Файл конфигурации не найден: {config_path}")
        print("Создайте config.json по образцу config.example.json")
        sys.exit(1)

    with open(config_path, "r", encoding="utf-8") as f:
        _config = json.load(f)

    # Переопределяем секреты из env-переменных (приоритет .env > config.json)
    _override_from_env(_config)

    _validate(_config)
    return _config


def _override_from_env(cfg: dict):
    """Переопределяет секретные поля значениями из переменных окружения."""
    env_map = {
        "TELEGRAM_TOKEN": ("telegram", "token"),
        "TELEGRAM_ALLOWED_USER_ID": ("telegram", "allowed_user_id"),
        "OPENROUTER_API_KEY": ("llm", "openrouter_api_key"),
        "LLM_VISION_MODEL": ("llm", "vision_model"),
        "KINOPOISK_API_KEY": ("apis", "kinopoisk_api_key"),
        "TMDB_API_KEY": ("apis", "tmdb_api_key"),
        "WHISPER_API_URL": ("whisper", "api_url"),
        "WHISPER_API_KEY": ("whisper", "api_key"),
        "WHISPER_MODEL": ("whisper", "model"),
        "PROXY_URL": ("proxy",),
    }

    for env_key, config_path in env_map.items():
        value = os.environ.get(env_key)
        if not value:
            continue

        if len(config_path) == 1:
            # Верхнеуровневый ключ (proxy)
            cfg[config_path[0]] = value
        elif len(config_path) == 2:
            section, key = config_path
            if section not in cfg:
                cfg[section] = {}
            # allowed_user_id должен быть int
            if key == "allowed_user_id":
                value = int(value)
            cfg[section][key] = value


def _validate(cfg: dict):
    """Базовая валидация обязательных полей."""
    required = [
        ("telegram.token", cfg.get("telegram", {}).get("token")),
        ("telegram.allowed_user_id", cfg.get("telegram", {}).get("allowed_user_id")),
        ("vault.path", cfg.get("vault", {}).get("path")),
        ("llm.openrouter_api_key", cfg.get("llm", {}).get("openrouter_api_key")),
    ]
    missing = [name for name, val in required if not val]
    if missing:
        print(f"[FATAL] Отсутствуют обязательные поля в config.json или .env: {', '.join(missing)}")
        sys.exit(1)

    vault = cfg["vault"]["path"]
    if not os.path.isdir(vault):
        print(f"[FATAL] Vault путь не существует: {vault}")
        sys.exit(1)


# --- Быстрый доступ к частым настройкам ---

def get_telegram_token() -> str:
    return load_config()["telegram"]["token"]

def get_allowed_user_id() -> int:
    return load_config()["telegram"]["allowed_user_id"]

def get_vault_path() -> str:
    return load_config()["vault"]["path"]

def get_default_file() -> str:
    return load_config()["vault"].get("default_file", "00_Inbox.md")

def get_openrouter_key() -> str:
    return load_config()["llm"]["openrouter_api_key"]

def get_llm_model() -> str:
    return load_config()["llm"].get("model", "nvidia/nemotron-3-super-120b-a12b:free")

def get_llm_temperature() -> float:
    return load_config()["llm"].get("temperature", 0.1)

def get_vision_model() -> str:
    """Возвращает модель для vision-анализа изображений."""
    return load_config()["llm"].get(
        "vision_model", "google/gemma-4-31b-it:free"
    )

def get_kinopoisk_key() -> str:
    return load_config()["apis"]["kinopoisk_api_key"]

def get_tmdb_key() -> str:
    return load_config()["apis"].get("tmdb_api_key", "")

def get_proxy() -> dict | None:
    proxy_url = load_config().get("proxy", "")
    if proxy_url:
        return {"http": proxy_url, "https": proxy_url}
    return None

def get_available_tags() -> list[str]:
    return load_config().get("tags", [])

def get_whisper_config() -> dict:
    return load_config().get("whisper", {})

def get_offset_file() -> str:
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "telegram_offset.txt")
