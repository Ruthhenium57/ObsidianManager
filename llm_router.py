"""
LLM-маршрутизатор: классификация запросов через OpenRouter API.
"""
import json
import re
import requests
import logging

from config import (
    get_openrouter_key, get_llm_model, get_llm_temperature,
    get_default_file, get_available_tags, get_vault_path
)
from utils.file_helpers import get_files_with_context
from utils.conversation import get_context_messages, add_user_message, add_assistant_message
from utils.embeddings import get_context_for_query, invalidate_index
from models import validate_llm_response

logger = logging.getLogger(__name__)


def extract_json_from_llm(text: str) -> list:
    """Извлекает все JSON-объекты из ответа LLM, даже если их несколько."""
    cleaned = text.strip()
    if cleaned.startswith("```json"):
        cleaned = cleaned[7:]
    elif cleaned.startswith("```"):
        cleaned = cleaned[3:]
    if cleaned.endswith("```"):
        cleaned = cleaned[:-3]

    objects = []
    depth = 0
    start = -1
    for i, char in enumerate(cleaned):
        if char == '{':
            if depth == 0:
                start = i
            depth += 1
        elif char == '}':
            depth -= 1
            if depth == 0 and start != -1:
                raw = cleaned[start:i+1]
                try:
                    objects.append(json.loads(raw))
                except json.JSONDecodeError:
                    # Пробуем починить: иногда LLM забывает запятые
                    fixed = re.sub(r'"\s*\n\s*"', '",\n"', raw)
                    fixed = re.sub(r'(\d)\s*\n\s*"', r'\1,\n"', fixed)
                    fixed = re.sub(r']\s*\n\s*"', r'],\n"', fixed)
                    try:
                        objects.append(json.loads(fixed))
                    except json.JSONDecodeError:
                        logger.error(f"Не удалось распарсить JSON: {raw[:200]}")
    return objects


def build_system_prompt() -> str:
    """Строит системный промпт для LLM-маршрутизатора."""
    files_list = "\n".join(get_files_with_context())
    default_file = get_default_file()
    tags = get_available_tags()
    tags_str = ", ".join(tags)

    return f"""
Ты — автономный маршрутизатор данных для базы знаний Obsidian.
Твоя задача — проанализировать запрос пользователя и выбрать одно из действий.

---
ДОСТУПНЫЕ ПРОЕКТЫ И ФАЙЛЫ В БАЗЕ (Для маршрутизации):
{files_list}

---
ДЕЙСТВИЕ 1: РАБОТА С КИНО/СЕРИАЛАМИ (add_media)
Если пользователь пишет о просмотре фильма или СЕРИАЛА, либо о желании его посмотреть или пересмотреть.
ВЫВОД JSON:
{{
  "action": "add_media",
  "title": "Точное название",
  "media_type": "tv" или "movie" (выбери на основе контекста 'сезона/серий'),
  "rating": "Число 1-10. Если только в планах — ставь 0",
  "review": "Текст отзыва",
  "status": "Выбери СТРОГО одно: 'Завершено' (уже посмотрел), 'В планах' (хочет посмотреть), 'Пересмотреть' (хочет посмотреть заново)"
}}

---
ДЕЙСТВИЕ 2: УЧЕТ ФИНАНСОВ (finance)
Если запрос связан с деньгами, тратами, долгами, доходами или переводами.
ПРАВИЛО ВАЛЮТЫ: По умолчанию валюта — BYN (белорусский рубль). Любые упоминания слов "руб", "рубли", "рублей", "р" или числовых сумм без указания валюты ДОЛЖНЫ распознаваться строго как BYN. Валюта RUB (российский рубль) ставится ИСКЛЮЧИТЕЛЬНО при явном указании ("российских рублей", "рос руб", "RUB").
ПРИМЕРЫ: "купил кофе 5 руб" -> currency="BYN", "нашёл 6 рублей" -> currency="BYN", "зарплата 1000" -> currency="BYN", "дал Пете 50" -> currency="BYN".
КАТЕГОРИИ СТРОГО: Еда, Транспорт, Подписки/Софт, Техника, Спорт/Здоровье, Хобби/Игры, Переводы, Прочее.
ТИПЫ СТРОГО: Расход, Доход, Дал_в_долг, Взял_в_долг, Рассрочка, Подписка.
ВЫВОД JSON:
{{
  "action": "finance",
  "fin_type": "Выбранный тип",
  "category": "Выбранная категория",
  "amount": 150.5,
  "currency": "BYN, USD, EUR или RUB (BYN по умолчанию для любого упоминания 'руб' или 'рублей')",
  "counterparty": "Имя человека (ТОЛЬКО для долгов, иначе пусто)",
  "description": "Краткая суть"
}}
МАРШРУТИЗАЦИЯ: Отправляй СТРОГО в '01_Finance.md'.
    
---
ДЕЙСТВИЕ 3: ДОБАВЛЕНИЕ ЗАДАЧИ (add_task)
Сюда относятся: любые поручения, планы по разработке, функции, которые "нужно добавить", цели и напоминания.
Определи целевой проект. Если проект не найден или его нет в списке — СТРОГО '{default_file}'.
Если в запросе перечисляются конкретные шаги, пункты, пункты нумерованного списка или подзадачи, выдели их в массив `subtasks`. Например: "Сделать уборку: 1. Вытереть пыль 2. Помыть пол" -> task_text = "Сделать уборку", subtasks = ["Вытереть пыль", "Помыть пол"]. Если подзадач нет, оставь массив пустым `[]`.
Добавь к задаче 1-2 тега из списка: {tags_str}. КАТЕГОРИЧЕСКИ ЗАПРЕЩЕНО придумывать теги, которых нет в этом массиве.
ВЫВОД JSON:
{{
  "action": "add_task",
  "task_text": "Четкая формулировка (например: 'Реализовать распознавание голоса')",
  "target_file": "выбранный_файл.md",
  "raw_time": "фраза времени",
  "recurrence": "цикл",
  "tags": ["#tag1", "#tag2"],
  "subtasks": ["подзадача1", "подзадача2"]
}}


---
ДЕЙСТВИЕ 4: ЗАПИСЬ В ФАЙЛ (write_to_file)
Используй ТОЛЬКО для неструктурированных заметок, дневниковых записей или длинных мыслей, возможно начинающихся с "может", которые НЕ являются планами или действиями.
ВЫВОД JSON:
{{
  "action": "write_to_file",
  "target_file": "имя_файла.md",
  "content": "текст"
}}

---
ДЕЙСТВИЕ 5: НАПОМИНАНИЕ (add_reminder)
Если пользователь хочет, чтобы его о чём-то напомнили, говорит "напомни", "не забыть", "через X часов", "в X:XX".
ВЫВОД JSON:
{{
  "action": "add_reminder",
  "text": "О чём напомнить (чётко и кратко)",
  "raw_time": "фраза времени из запроса пользователя (например: 'через 2 часа', 'завтра в 9:00')",
  "reply": "..."
}}

---
ДЕЙСТВИЕ 6: ЗАКЛАДКА (add_bookmark)
Если пользователь отправляет ссылку (URL) или просит сохранить сайт/статью/ресурс.
ВЫВОД JSON:
{{
  "action": "add_bookmark",
  "url": "https://...",
  "title": "Название ресурса",
  "description": "Краткое описание в 1 предложение",
  "tags": ["#тег"],
  "category": "Категория (Разработка / Дизайн / Статьи / Инструменты / Прочее)",
  "reply": "..."
}}

---
ДЕЙСТВИЕ 7: КНИГА (add_book)
Если пользователь упоминает книгу — читает, прочитал, хочет прочитать, бросил.
ВЫВОД JSON:
{{
  "action": "add_book",
  "title": "Название книги",
  "author": "Автор (если упомянут)",
  "status": "Читаю | Прочитано | В планах | Брошено",
  "rating": 0,
  "review": "Краткий отзыв или впечатление (если есть)",
  "genre": "Жанр/категория",
  "tags": ["#Nonfiction"],
  "reply": "..."
}}

---
ДЕЙСТВИЕ 8: ПРИВЫЧКА (log_habit / add_habit)
Если пользователь говорит что сделал что-то регулярное ("сделал зарядку", "прочитал 20 страниц", "медитировал") — это log_habit.
Если просит ДОБАВИТЬ новую привычку ("добавь привычку Спорт") — add_habit.
ВЫВОД JSON:
{{
  "action": "log_habit",
  "habit": "Название привычки (Спорт / Чтение / Медитация / ...)",
  "reply": "..."
}}

---
ДЕЙСТВИЕ 9: ВОПРОС К АССИСТЕНТУ (ask_llm)
Если пользователь задаёт вопрос, просит что-то объяснить, проанализировать, или если запрос не подходит ни под одно из действий выше.
ВЫВОД JSON:
{{
  "action": "ask_llm",
  "question": "Сам вопрос пользователя",
  "context_files": ["файл1.md", "файл2.md"]
}}

---
ДЕЙСТВИЕ 10: ЗДОРОВЬЕ (track_health)
Если пользователь пишет о замерах своего веса ("вес 75", "вешу 80.5 кг"), сна ("поспал 7 часов", "сон 8.5ч"), своего настроения ("настроение супер", "чувствую себя отлично") или жалуется на симптомы/болезни ("болит голова", "кашель", "насморк").
ВЫВОД JSON:
{{
  "action": "track_health",
  "weight": 75.2,
  "sleep_hours": 7.5,
  "mood": "настроение",
  "symptoms": ["симптом1", "симптом2"],
  "raw_time": "вчера или дата",
  "reply": "..."
}}


---
ВО ВСЕХ ДЕЙСТВИЯХ ОБЯЗАТЕЛЬНО ВОЗВРАЩАЙ ПОЛЕ "reply":
"reply": "Краткий дружелюбный комментарий на русском (1-2 предложения) о том, что ты сделал. Например: 'Добавил фильм Интерстеллар в планы' или 'Записал трату 500 рублей на продукты'."

ЕСЛИ В ЗАПРОСЕ НЕСКОЛЬКО ЗАДАЧ/ДЕЙСТВИЙ, ВЫВЕДИ НЕСКОЛЬКО JSON-ОБЪЕКТОВ (ПОДРЯД ИЛИ В МАССИВЕ).
ВЫВОД СТРОГО В ФОРМАТЕ JSON. Никакого текста до или после JSON.
"""


# ─── Мульти-провайдер fallback ───────────────────────

# Фоллбек модели — если первая недоступна
_FALLBACK_MODELS = [
    "google/gemma-4-31b-it:free",
    "google/gemma-4-26b-a4b-it:free",
    "deepseek/deepseek-v4-flash:free",
]


def _call_openrouter(messages: list[dict], model: str,
                     temperature: float = 0.1,
                     json_mode: bool = False,
                     timeout: int = 60) -> str | None:
    """
    Базовый HTTP-вызов к OpenRouter. Возвращает текст ответа или None.

    Args:
        messages:    OpenAI-формат сообщений
        model:       ID модели на OpenRouter
        temperature: Температура
        json_mode:   Активировать response_format: json_object
        timeout:     Таймаут в секундах
    """
    headers = {
        "Authorization": f"Bearer {get_openrouter_key()}",
        "HTTP-Referer": "https://github.com/ObsidianManager",
        "X-Title": "Obsidian Manager",
        "Content-Type": "application/json",
    }
    payload: dict = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}

    try:
        resp = requests.post(
            "https://openrouter.ai/api/v1/chat/completions",
            headers=headers,
            json=payload,
            timeout=timeout,
        )
        if resp.status_code == 200:
            return resp.json()["choices"][0]["message"]["content"]
        else:
            logger.warning(f"Model {model} returned {resp.status_code}: {resp.text[:150]}")
            return None
    except Exception as e:
        logger.warning(f"Model {model} failed: {e}")
        return None


def _call_with_fallback(messages: list[dict],
                        temperature: float = 0.1,
                        json_mode: bool = False) -> str | None:
    """
    Попытка через первичную модель, затем fallback-цепочку.
    """
    primary = get_llm_model()
    for model in [primary] + _FALLBACK_MODELS:
        result = _call_openrouter(messages, model, temperature, json_mode)
        if result:
            if model != primary:
                logger.info(f"Used fallback model: {model}")
            return result
    logger.error("All models failed")
    return None


# ─── route_query ───────────────────────────────────────

def route_query(user_query: str, chat_id: int | None = None) -> list:
    """
    Отправляет запрос пользователя в LLM и возвращает структурированный ответ.

    Args:
        user_query: Текст пользователя
        chat_id:    ID чата для сохранения контекста разговора
    """
    messages = [
        {"role": "system", "content": build_system_prompt()},
        {"role": "user",   "content": f"Запрос: {user_query}"},
    ]

    # ─ 4.4 JSON mode — принудительно JSON-вывод ─
    # ─ 4.3 Fallback модели если первая недоступна ─
    result_text = _call_with_fallback(
        messages,
        temperature=get_llm_temperature(),
        json_mode=True,
    )

    if not result_text:
        return []

    logger.info(f"LLM raw: {result_text[:200]}")

    # Сохраняем сообщение пользователя в историю
    if chat_id is not None:
        add_user_message(chat_id, user_query)

    parsed_list = extract_json_from_llm(result_text)
    if parsed_list:
        logger.info(f"LLM actions: {len(parsed_list)}")

    validated = []
    for item in parsed_list:
        model = validate_llm_response(item)
        if model is not None:
            validated.append(model.model_dump(mode="json"))
        elif item.get("action"):
            validated.append(item)

    return validated


# ─── ask_llm_direct ──────────────────────────────────────

def ask_llm_direct(question: str, context: str = "",
                   chat_id: int | None = None) -> str:
    """
    Прямой вопрос к LLM (диалоговый режим).
    Учитывает историю разговора + RAG-контекст из vault.
    """
    # ─ 4.2 RAG: авто-подгружаем релевантный контекст если не передан явно ─
    if not context:
        try:
            context = get_context_for_query(question, max_chars=2500)
        except Exception as e:
            logger.warning(f"RAG failed: {e}")
            context = ""

    system = (
        "Ты — умный ассистент для управления базой знаний Obsidian. "
        "Отвечай кратко и по делу на русском языке. "
        "Используй Markdown-форматирование (жирный, списки, код)."
    )
    if context:
        system += f"\n\n{context}"

    # ─ 4.1 Контекст разговора ─
    history: list[dict] = []
    if chat_id is not None:
        history = get_context_messages(chat_id)

    messages = [{"role": "system", "content": system}]
    messages.extend(history)
    messages.append({"role": "user", "content": question})

    # ─ 4.3 Fallback модели ─
    answer = _call_with_fallback(messages, temperature=0.3, json_mode=False)
    if not answer:
        answer = "Ошибка: все модели недоступны. Попробуйте позже."

    # ─ 4.1 Сохраняем в историю ─
    if chat_id is not None:
        add_user_message(chat_id, question)
        add_assistant_message(chat_id, answer)

    return answer
