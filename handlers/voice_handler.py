"""
Обработчик голосовых сообщений: скачивание + транскрибация через Whisper API.
"""
import os
import tempfile
from utils import http_client
import logging

from config import get_whisper_config

logger = logging.getLogger(__name__)


def transcribe_voice(voice_file_path: str) -> str | None:
    """
    Транскрибирует аудиофайл через Whisper-совместимый API.
    Поддерживает: OpenAI, Groq, локальный whisper-server.
    
    Возвращает текст или None при ошибке.
    """
    whisper_cfg = get_whisper_config()
    api_url = whisper_cfg.get("api_url", "")
    api_key = whisper_cfg.get("api_key", "")
    model = whisper_cfg.get("model", "whisper-large-v3")

    if not api_url or not api_key:
        logger.warning("Whisper API не настроен (api_url или api_key пустой). Пропускаем транскрибацию.")
        return None

    try:
        headers = {"Authorization": f"Bearer {api_key}"}

        with open(voice_file_path, "rb") as f:
            files = {"file": (os.path.basename(voice_file_path), f, "audio/ogg")}
            data = {
                "model": model,
                "language": "ru",
                "response_format": "text"
            }
            response = http_client.post(api_url, headers=headers, files=files, data=data, timeout=30)

        if response.status_code == 200:
            text = response.text.strip()
            logger.info(f"Транскрибация: '{text[:100]}...'")
            return text
        else:
            logger.error(f"Whisper API error {response.status_code}: {response.text[:200]}")
            return None

    except Exception as e:
        logger.error(f"Whisper transcription failed: {e}")
        return None


def handle_voice(bot, file_id: str) -> str | None:
    """
    Полный пайплайн: скачать файл из Telegram → транскрибировать.
    Возвращает распознанный текст или None.
    """
    # Создаём временный файл
    temp_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "temp")
    os.makedirs(temp_dir, exist_ok=True)
    temp_path = os.path.join(temp_dir, f"voice_{file_id}.ogg")

    try:
        # Скачиваем
        if not bot.download_file(file_id, temp_path):
            return None

        # Транскрибируем
        text = transcribe_voice(temp_path)
        return text

    finally:
        # Чистим временный файл
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except Exception:
                pass
