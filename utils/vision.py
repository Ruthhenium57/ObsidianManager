"""
Vision Analysis — анализ изображений через мультимодальный LLM (OpenRouter).

Использует отдельную vision-модель (по умолчанию google/gemma-4-31b-it:free).
Изображение передаётся как base64 — Telegram-фото приватны, URL не работает.

Возвращает структурированный VisionResult с описанием, тегами и типом контента.
"""
import base64
import json
import logging
import mimetypes
import os
import re

import requests

from config import get_openrouter_key, get_vision_model, get_proxy

logger = logging.getLogger(__name__)

# ─── Системный промпт ───────────────────────────────────────

_SYSTEM_PROMPT = """Ты — ассистент для анализа изображений и создания заметок в Obsidian.

Проанализируй изображение и верни JSON со следующей структурой:
{
  "type": "<тип контента>",
  "title": "<короткий заголовок заметки, 3-7 слов>",
  "description": "<полное описание, 2-5 предложений>",
  "extracted_text": "<весь текст с изображения, если есть, иначе null>",
  "tags": ["#тег1", "#тег2"],
  "action": "<рекомендуемое действие: save_note | add_task | finance | add_media>"
}

Типы контента (type):
- receipt — чек, квитанция, счёт
- document — документ, контракт, письмо
- screenshot — скриншот экрана/приложения
- note_handwritten — рукописная заметка
- book_page — страница книги, статья
- whiteboard — доска, схема, диаграмма
- food — еда, напиток (для трат)
- product — товар, упаковка, штрихкод
- person — человек, портрет
- place — место, пейзаж, архитектура
- meme — мем, юмористическое изображение
- art — произведение искусства
- photo — обычная фотография

Для action:
- receipt → finance
- document/book_page/whiteboard/note_handwritten → save_note
- product → save_note или finance
- всё остальное → save_note

Отвечай ТОЛЬКО JSON, без markdown-обёртки."""

# ─── Pydantic-like result ────────────────────────────────────

class VisionResult:
    """Результат vision-анализа."""
    def __init__(self, data: dict):
        self.type: str = data.get("type", "photo")
        self.title: str = data.get("title", "Фото")
        self.description: str = data.get("description", "")
        self.extracted_text: str | None = data.get("extracted_text")
        self.tags: list[str] = data.get("tags", [])
        self.action: str = data.get("action", "save_note")
        self.raw: dict = data

    def to_obsidian_note(self, image_link: str) -> str:
        """
        Генерирует Markdown-заметку для Obsidian.

        Args:
            image_link: Obsidian-ссылка вида ![[Attachments/photo_xxx.jpg]]

        Returns:
            Полная markdown-заметка.
        """
        lines = [
            f"# {self.title}",
            "",
            image_link,
            "",
            f"## Описание",
            "",
            self.description,
        ]

        if self.extracted_text:
            lines += [
                "",
                "## Текст на изображении",
                "",
                "```",
                self.extracted_text,
                "```",
            ]

        if self.tags:
            lines += ["", " ".join(self.tags)]

        return "\n".join(lines)

    def to_finance_data(self) -> dict | None:
        """
        Пытается извлечь финансовые данные из receipt-изображения.
        Возвращает dict для дальнейшего показа пользователю (не авто-запись).
        """
        if self.type != "receipt":
            return None
        return {
            "description": self.title,
            "raw_text": self.extracted_text or self.description,
        }

    def __repr__(self) -> str:
        return f"VisionResult(type={self.type!r}, title={self.title!r}, tags={self.tags})"


# ─── Core API call ──────────────────────────────────────────

def _encode_image(image_path: str) -> tuple[str, str]:
    """
    Кодирует изображение в base64 data URI.

    Returns:
        (data_uri, mime_type)
    """
    mime_type, _ = mimetypes.guess_type(image_path)
    if not mime_type or not mime_type.startswith("image/"):
        # Fallback для .jpg без расширения
        ext = os.path.splitext(image_path)[1].lower()
        mime_map = {".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                    ".png": "image/png", ".webp": "image/webp",
                    ".gif": "image/gif"}
        mime_type = mime_map.get(ext, "image/jpeg")

    with open(image_path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode("utf-8")

    data_uri = f"data:{mime_type};base64,{b64}"
    return data_uri, mime_type


def _extract_json(text: str) -> dict | None:
    """Извлекает JSON из ответа модели (может быть обёрнут в ```json)."""
    # Пробуем прямой парсинг
    try:
        return json.loads(text.strip())
    except json.JSONDecodeError:
        pass

    # Ищем JSON в markdown-блоке
    match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(1))
        except json.JSONDecodeError:
            pass

    # Ищем первый JSON-объект
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(0))
        except json.JSONDecodeError:
            pass

    return None


def analyze_image(image_path: str, user_hint: str = "") -> VisionResult | None:
    """
    Анализирует изображение с помощью vision LLM.

    Args:
        image_path: Путь к файлу изображения (jpg/png/webp).
        user_hint: Дополнительный контекст от пользователя (caption).

    Returns:
        VisionResult или None при ошибке.
    """
    model = get_vision_model()
    api_key = get_openrouter_key()
    proxy = get_proxy()

    logger.info(f"Vision analysis: {os.path.basename(image_path)} via {model}")

    try:
        data_uri, mime_type = _encode_image(image_path)
    except Exception as e:
        logger.error(f"Failed to encode image: {e}")
        return None

    # Проверка размера (OpenRouter лимит ~5MB base64)
    if len(data_uri) > 5 * 1024 * 1024:
        logger.warning(f"Image too large for vision API: {len(data_uri)//1024}KB (base64)")
        return _fallback_result(image_path, "Изображение слишком большое для анализа")

    user_content = [
        {
            "type": "image_url",
            "image_url": {"url": data_uri}
        },
        {
            "type": "text",
            "text": f"Проанализируй это изображение.{' Подсказка пользователя: ' + user_hint if user_hint else ''}"
        }
    ]

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user",   "content": user_content},
        ],
        "max_tokens": 1024,
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
    }

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/ObsidianManager",
        "X-Title": "ObsidianManager Bot",
    }

    try:
        resp = requests.post(
            "https://openrouter.ai/api/v1/chat/completions",
            json=payload,
            headers=headers,
            proxies=proxy,
            timeout=60,
        )

        if resp.status_code != 200:
            logger.error(f"Vision API error {resp.status_code}: {resp.text[:300]}")
            return _fallback_result(image_path, f"API error {resp.status_code}")

        result = resp.json()
        raw_text = result["choices"][0]["message"]["content"]
        logger.debug(f"Vision raw response: {raw_text[:200]}")

        data = _extract_json(raw_text)
        if not data:
            logger.error(f"Failed to parse vision response as JSON: {raw_text[:200]}")
            return _fallback_result(image_path, raw_text[:200])

        vision = VisionResult(data)
        logger.info(f"Vision result: type={vision.type}, title={vision.title!r}, action={vision.action}")
        return vision

    except requests.Timeout:
        logger.error("Vision API timeout (>60s)")
        return _fallback_result(image_path, "Таймаут анализа изображения")
    except Exception as e:
        logger.error(f"Vision analysis failed: {e}", exc_info=True)
        return _fallback_result(image_path, str(e))


def _fallback_result(image_path: str, error_hint: str = "") -> VisionResult:
    """Возвращает базовый VisionResult при неудаче (бот сохранит фото без анализа)."""
    name = os.path.splitext(os.path.basename(image_path))[0]
    return VisionResult({
        "type": "photo",
        "title": f"Фото {name}",
        "description": error_hint or "Анализ недоступен.",
        "extracted_text": None,
        "tags": [],
        "action": "save_note",
        "_fallback": True,
    })
