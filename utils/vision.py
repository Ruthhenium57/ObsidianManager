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

from utils import http_client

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

# Типы, для которых action автоматически переопределяется
_ACTION_OVERRIDES = {
    "receipt": "finance",
    "food": "finance",
}


class VisionResult:
    """Результат vision-анализа."""
    def __init__(self, data: dict):
        self.type: str = data.get("type", "photo")
        self.title: str = data.get("title", "Фото")
        self.description: str = data.get("description", "")
        self.extracted_text: str | None = data.get("extracted_text")
        self.tags: list[str] = data.get("tags", [])
        raw_action: str = data.get("action", "save_note")
        # Принудительный override: чек/еда → всегда finance
        self.action: str = _ACTION_OVERRIDES.get(self.type, raw_action)
        if self.action != raw_action:
            logger.debug(f"VisionResult: action override {raw_action!r} → {self.action!r} (type={self.type!r})")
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

    def to_finance_params(self, user_hint: str = "") -> dict:
        """
        Извлекает финансовые параметры (amount, currency, category, description)
        из результатов анализа чека для автоматической записи.

        Args:
            user_hint: Подпись пользователя к фото (caption) — используется для
                       определения типа долга и контрагента.
        """
        import re
        
        text_to_search = f"{self.title} {self.description} {self.extracted_text or ''}".lower()
        hint = user_hint.strip().lower()
        
        # ─── Определение fin_type из подписи ───
        # Ключевые слова для «Дал в долг» (я заплатил за кого-то)
        _gave_debt_kw = [
            "дал в долг", "в долг", "долг", "одолжил", "дал",
            "заплатил за", "оплатил за",
        ]
        # Ключевые слова для «Взял в долг» (мне дали в долг)
        _took_debt_kw = [
            "взял в долг", "занял", "взял", "мне дали в долг",
        ]
        # Ключевые слова для «Доход»
        _income_kw = [
            "доход", "зарплата", "получил", "перевод", "income",
        ]

        fin_type = "Расход"  # дефолт
        counterparty = ""

        if hint:
            if any(kw in hint for kw in _took_debt_kw):
                fin_type = "Взял_в_долг"
            elif any(kw in hint for kw in _gave_debt_kw):
                fin_type = "Дал_в_долг"
            elif any(kw in hint for kw in _income_kw):
                fin_type = "Доход"

            # Пытаемся извлечь контрагента — первое слово с заглавной буквы после ключевого слова
            # Пример: «долг Коля», «дал Максиму», «взял у Пети»
            cp_match = re.search(
                r"(?:долг|дал|взял|одолжил|заплатил за|оплатил за|у|от|для)\s+([А-ЯA-Z][а-яa-z]+)",
                user_hint,  # ищем с оригинальным регистром
            )
            if cp_match:
                counterparty = cp_match.group(1)
        
        # ─── Регулярные выражения для поиска сумм и валют ───
        currency_map = {
            "byn": "BYN",
            "руб": "BYN",
            "р.": "BYN",
            "rub": "RUB",
            "usd": "USD",
            "$": "USD",
            "eur": "EUR",
            "€": "EUR"
        }
        
        amount = 0.0
        currency = "BYN"  # Дефолт для Беларуси
        
        # Шаблоны поиска
        patterns = [
            r"(\d+(?:[.,]\d+)?)\s*(byn|руб|rub|usd|\$|eur|€|р\.)",
            r"(byn|руб|rub|usd|\$|eur|€)\s*(\d+(?:[.,]\d+)?)",
            r"(?:сумма|итого|total|spent)\s*[:\-]?\s*(\d+(?:[.,]\d+)?)"
        ]
        
        for pattern in patterns:
            for match in re.finditer(pattern, text_to_search):
                groups = match.groups()
                val1 = groups[0]
                val2 = groups[1] if len(groups) > 1 else None
                
                try:
                    if val2:
                        if val2.strip() in currency_map:
                            amount = float(val1.replace(",", "."))
                            currency = currency_map[val2.strip()]
                            break
                        elif val1.strip() in currency_map:
                            amount = float(val2.replace(",", "."))
                            currency = currency_map[val1.strip()]
                            break
                    else:
                        amount = float(val1.replace(",", "."))
                        break
                except ValueError:
                    continue
            if amount > 0:
                break
                
        if amount <= 0:
            match = re.search(r"(?:сумма|итого|spent|total)\D*(\d+(?:[.,]\d+)?)", text_to_search)
            if match:
                try:
                    amount = float(match.group(1).replace(",", "."))
                except ValueError:
                    pass
                    
        # ─── Определение категории ───
        category = "Прочее"
        category_keywords = {
            "Еда": ["еда", "kfc", "доставка", "продукты", "ресторан", "кафе", "пицца", "суши", "бургер", "food", "#food", "кофе", "tea", "coffee"],
            "Покупки": ["покупка", "одежда", "обувь", "техника", "purchase", "shopping", "#purchases"],
            "Здоровье": ["аптека", "врач", "лекарства", "здоровье", "health", "#health", "медицина"],
            "Транспорт": ["такси", "автобус", "метро", "бензин", "заправка", "транспорт", "taxi", "car"],
            "Жилье": ["коммуналка", "аренда", "свет", "вода", "интернет", "быт", "home", "#home"],
            "Развлечения": ["кино", "театр", "игры", "подписка", "развлечения", "hobby", "#hobby", "entertainment"]
        }
        
        for cat, keywords in category_keywords.items():
            if any(kw in text_to_search for kw in keywords):
                category = cat
                break
                
        result = {
            "fin_type": fin_type,
            "category": category,
            "amount": amount,
            "currency": currency,
            "description": self.title,
        }
        if counterparty:
            result["counterparty"] = counterparty
        return result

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


def _try_repair_truncated_json(text: str) -> dict | None:
    """
    Пытается восстановить оборванный JSON, закрывая незакрытые структуры.
    Стратегия: находим последнее завершённое поле, закрываем JSON-объект.
    """
    # Обрезаем до последней полной строки или завершённого значения
    # Убираем trailing незавершённую часть (незакрытые строки, обрывы)
    truncated = text.strip()

    # Попытка 1: закрыть объект добавив } или }}
    for suffix in ("}", "}}", "\"}}", "\"}"):
        try:
            return json.loads(truncated + suffix)
        except json.JSONDecodeError:
            pass

    # Попытка 2: обрезать до последней запятой и закрыть
    # Ищем последнее корректное поле (k: v)
    # Убираем всё после последнего полного поля
    last_valid = truncated
    for i in range(len(truncated) - 1, 0, -1):
        ch = truncated[i]
        if ch in (',', '{'):
            candidate = truncated[:i] + "}"
            try:
                parsed = json.loads(candidate)
                if isinstance(parsed, dict):
                    logger.warning(f"Partial JSON repaired: trimmed {len(truncated) - i} chars")
                    return parsed
            except json.JSONDecodeError:
                continue

    return None


def _extract_json(text: str) -> dict | None:
    """Извлекает JSON из ответа модели. Поддерживает обрезанные ответы."""
    clean = text.strip()

    # 1. Прямой парсинг
    try:
        return json.loads(clean)
    except json.JSONDecodeError:
        pass

    # 2. JSON в markdown-блоке (```json ... ```)
    match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", clean, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(1))
        except json.JSONDecodeError:
            pass

    # 3. Первый JSON-объект в тексте
    match = re.search(r"\{.*\}", clean, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(0))
        except json.JSONDecodeError:
            # 4. Попытка починить обрезанный объект
            partial = match.group(0)
            repaired = _try_repair_truncated_json(partial)
            if repaired:
                return repaired

    # 5. Попытка починить весь текст как обрезанный JSON
    if clean.startswith("{"):
        repaired = _try_repair_truncated_json(clean)
        if repaired:
            return repaired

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
    
    # Трафик для Gemma/vision пускаем через прокси (по умолчанию локальный http://127.0.0.1:7890)
    vision_proxy_url = os.environ.get("VISION_PROXY_URL") or os.environ.get("VISION_PROXY") or "http://127.0.0.1:7890"
    proxy = {"http": vision_proxy_url, "https": vision_proxy_url}

    logger.info(f"Vision analysis: {os.path.basename(image_path)} via {model} (proxy: {vision_proxy_url})")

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
        "HTTP-Referer": "https://github.com/ObsidianStorage",
        "X-Title": "ObsidianStorage Bot",
    }

    import time
    max_retries = 3
    backoff = 2.0  # seconds

    for attempt in range(max_retries):
        try:
            resp = http_client.post(
                "https://openrouter.ai/api/v1/chat/completions",
                json=payload,
                headers=headers,
                proxies=proxy,
                timeout=60,
            )

            if resp.status_code == 429:
                logger.warning(f"Vision API returned 429 (Rate Limit). Retrying in {backoff}s... (Attempt {attempt+1}/{max_retries})")
                time.sleep(backoff)
                backoff *= 2
                continue

            if resp.status_code != 200:
                logger.error(f"Vision API error {resp.status_code}: {resp.text[:300]}")
                if attempt < max_retries - 1:
                    time.sleep(backoff)
                    backoff *= 2
                    continue
                return _fallback_result(image_path, f"API error {resp.status_code}")

            result = resp.json()
            if not result or "choices" not in result or result["choices"] is None or len(result["choices"]) == 0:
                logger.error(f"Vision API returned invalid JSON structure (no choices): {result}")
                raise KeyError("choices missing or null in API response")

            raw_text = result["choices"][0]["message"]["content"]
            logger.debug(f"Vision raw response: {raw_text[:200]}")

            data = _extract_json(raw_text)
            if not data:
                logger.error(f"Failed to parse vision response as JSON: {raw_text[:200]}")
                return _fallback_result(image_path, raw_text[:200])

            vision = VisionResult(data)
            logger.info(f"Vision result: type={vision.type}, title={vision.title!r}, action={vision.action}")
            return vision

        except Exception as e:
            logger.error(f"Vision analysis attempt {attempt+1} failed: {e}")
            if attempt < max_retries - 1:
                time.sleep(backoff)
                backoff *= 2
                continue
            return _fallback_result(image_path, str(e))

    return _fallback_result(image_path, "Превышено количество попыток анализа")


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
