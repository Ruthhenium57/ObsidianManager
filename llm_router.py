"""
LLM-маршрутизатор: классификация запросов через OpenRouter API.
"""
import json
import re
import time
from collections import OrderedDict
import logging

from utils import http_client
from config import (
    get_openrouter_key, get_llm_model, get_llm_temperature,
    get_default_file, get_available_tags, get_vault_path
)
from utils.file_helpers import get_files_with_context
from utils.conversation import get_context_messages, add_user_message, add_assistant_message
from utils.embeddings import get_context_for_query, invalidate_index
from models import validate_llm_response

logger = logging.getLogger(__name__)


# ─── Circuit Breaker & LRU TTL Cache ──────────────────────────

class CircuitBreaker:
    """Паттерн Circuit Breaker для защиты от сбоев моделей OpenRouter."""
    def __init__(self, failure_threshold: int = 3, recovery_time: int = 300):
        self.failure_threshold = failure_threshold
        self.recovery_time = recovery_time  # 5 минут по умолчанию
        self.state = "CLOSED"  # CLOSED, OPEN, HALF-OPEN
        self.failures = []
        self.last_state_change = time.time()

    def record_failure(self):
        now = time.time()
        self.failures.append(now)
        self.failures = [f for f in self.failures if now - f < self.recovery_time]
        
        if len(self.failures) >= self.failure_threshold:
            if self.state != "OPEN":
                self.state = "OPEN"
                self.last_state_change = now
                logger.warning(f"Circuit Breaker переключён в состояние OPEN. Блокировка на {self.recovery_time}с.")

    def record_success(self):
        self.failures = []
        if self.state != "CLOSED":
            self.state = "CLOSED"
            self.last_state_change = time.time()
            logger.info("Circuit Breaker восстановлен в CLOSED состояние.")

    def can_attempt(self) -> bool:
        now = time.time()
        if self.state == "OPEN":
            if now - self.last_state_change > self.recovery_time:
                self.state = "HALF-OPEN"
                self.last_state_change = now
                logger.info("Circuit Breaker перешёл в HALF-OPEN, пробуем один запрос.")
                return True
            return False
        return True


class LRUTTLCache:
    """Простой LRU кэш со временем жизни записи (TTL) в секундах."""
    def __init__(self, maxsize: int = 100, ttl_seconds: int = 120):
        self.maxsize = maxsize
        self.ttl_seconds = ttl_seconds
        self.cache = OrderedDict()

    def get(self, key):
        if key not in self.cache:
            return None
        val, ts = self.cache[key]
        if time.time() - ts > self.ttl_seconds:
            self.cache.pop(key)
            return None
        self.cache.move_to_end(key)
        return val

    def set(self, key, value):
        if key in self.cache:
            self.cache.pop(key)
        elif len(self.cache) >= self.maxsize:
            self.cache.popitem(last=False)
        self.cache[key] = (value, time.time())


# Глобальные инстансы кэша и брейкеров по моделям
_route_cache = LRUTTLCache(maxsize=100, ttl_seconds=120)
_model_breakers: dict[str, CircuitBreaker] = {}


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
    """Строит системный промпт для LLM-маршрутизатора с few-shot примерами."""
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
"reply": "Эмоциональный, дружелюбный, живой и персонализированный комментарий на русском языке с использованием уместных эмодзи (1-2 предложения). Будь классным цифровым ассистентом, подними настроение пользователю, подбодри его или пошути в тему!"

---
FEW-SHOT ПРИМЕРЫ ДЛЯ ТОЧНОЙ МАРШРУТИЗАЦИИ:

1. Запрос: "посмотрел фильм Дюна 2 в кинотеатре, 10 из 10, шедевр!"
Ответ:
{{
  "action": "add_media",
  "title": "Дюна: Часть вторая",
  "media_type": "movie",
  "rating": 10,
  "review": "Шедевр!",
  "status": "Завершено",
  "reply": "Добавил Дюну 2 в твою кинотеку! 🎬 Оценка 10/10 — это мощно! 🚀"
}}

2. Запрос: "купил кофе за 6.5 рублей"
Ответ:
{{
  "action": "finance",
  "fin_type": "Расход",
  "category": "Еда",
  "amount": 6.5,
  "currency": "BYN",
  "counterparty": "",
  "description": "кофе",
  "reply": "Записал 6.50 BYN на кофе! ☕️ Приятного кофепития! 😊"
}}

3. Запрос: "надо завтра сделать генеральную уборку: 1. Помыть пол 2. Протереть пыль"
Ответ:
{{
  "action": "add_task",
  "task_text": "сделать генеральную уборку",
  "target_file": "{default_file}",
  "raw_time": "завтра",
  "recurrence": null,
  "tags": ["#todo"],
  "subtasks": ["Помыть пол", "Протереть пыль"],
  "reply": "Добавил задачу по уборке и расписал подзадачи! 🧹 Чистота — залог здоровья! 😉"
}}

4. Запрос: "напомни позвонить врачу в 16:30"
Ответ:
{{
  "action": "add_reminder",
  "text": "позвонить врачу",
  "raw_time": "в 16:30",
  "reply": "Понял! ⏰ Напомню позвонить врачу сегодня в 16:30! Будь здоров! 🏥"
}}

5. Запрос: "начал читать книгу Чистый код Роберта Мартина"
Ответ:
{{
  "action": "add_book",
  "title": "Чистый код",
  "author": "Роберт Мартин",
  "status": "Читаю",
  "rating": 0,
  "review": "",
  "genre": "Разработка",
  "tags": ["#Nonfiction"],
  "reply": "Отличный выбор! 📚 Добавил 'Чистый код' в процесс чтения. Пусть код пишется легко! 💻"
}}

6. Запрос: "сделал зарядку сегодня утром"
Ответ:
{{
  "action": "log_habit",
  "habit": "Спорт",
  "reply": "Зарядка выполнена! 🤸‍♂️ Отличное начало дня, так держать! 🔥"
}}

7. Запрос: "почему небо голубое?"
Ответ:
{{
  "action": "ask_llm",
  "question": "почему небо голубое?",
  "context_files": [],
  "reply": "Свет рассеивается в атмосфере Земли, и голубой свет рассеивается сильнее всего. 🌌 Хочешь подробнее?"
}}

---
НЕГАТИВНЫЕ ПРИМЕРЫ (КАК ДЕЛАТЬ НЕЛЬЗЯ):
- НЕ выдумывай теги, которых нет в списке tags!
- НЕ путай "напомни..." (add_reminder) и "добавить задачу..." (add_task).
- НЕ используй "write_to_file" для финансовых трат или конкретных задач! Используй строго специализированные action.

ЕСЛИ В ЗАПРОСЕ НЕСКОЛЬКО ЗАДАЧ/ДЕЙСТВИЙ, ВЫВЕДИ НЕСКОЛЬКО JSON-ОБЪЕКТОВ (ПОДРЯД ИЛИ В МАССИВЕ).
ВЫВОД СТРОГО В ФОРМАТЕ JSON. Никакого текста до или после JSON.
"""


# ─── Мульти-провайдер fallback ───────────────────────

# Фоллбек модели — если первая недоступна
_FALLBACK_MODELS = [
    "google/gemma-2-9b-it:free",
    "qwen/qwen-2.5-7b-instruct:free",
    "meta-llama/llama-3-8b-instruct:free",
]


def _call_openrouter(messages: list[dict], model: str,
                     temperature: float = 0.1,
                     json_mode: bool = False,
                     timeout: int = 60) -> str | None:
    """
    Базовый HTTP-вызов к OpenRouter через единый http_client.
    """
    headers = {
        "Authorization": f"Bearer {get_openrouter_key()}",
        "HTTP-Referer": "https://github.com/ObsidianStorage",
        "X-Title": "Obsidian Storage Manager",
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
        resp = http_client.post(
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
    Попытка через первичную модель, затем fallback-цепочку с проверкой Circuit Breaker.
    """
    primary = get_llm_model()
    for model in [primary] + _FALLBACK_MODELS:
        breaker = _model_breakers.setdefault(model, CircuitBreaker())
        if not breaker.can_attempt():
            logger.warning(f"Circuit Breaker: пропуск модели {model} (состояние OPEN/ошибки)")
            continue

        result = _call_openrouter(messages, model, temperature, json_mode)
        if result:
            breaker.record_success()
            if model != primary:
                logger.info(f"Использована fallback-модель: {model}")
            return result
        else:
            breaker.record_failure()
            
    logger.error("Все модели OpenRouter вернули ошибку.")
    return None


# ─── route_query ───────────────────────────────────────

def route_query(user_query: str, chat_id: int | None = None) -> list:
    """
    Отправляет запрос пользователя в LLM и возвращает структурированный ответ.
    С авто-retry до 2 раз в случае пустого/невалидного ответа.
    """
    # ─── D3: Fast Patterns ───
    from utils.fast_patterns import match_fast_patterns
    fast_match = match_fast_patterns(user_query)
    if fast_match:
        logger.info(f"Fast pattern matched: {fast_match}")
        if chat_id is not None:
            add_user_message(chat_id, user_query)
        return fast_match

    # ─── LRU Cache Check ───
    cached_val = _route_cache.get(user_query)
    if cached_val is not None:
        logger.info(f"LRU Cache hit for query: {user_query}")
        if chat_id is not None:
            add_user_message(chat_id, user_query)
        return cached_val

    import time
    messages = [
        {"role": "system", "content": build_system_prompt()},
        {"role": "user",   "content": f"Запрос: {user_query}"},
    ]

    for attempt in range(3):
        result_text = _call_with_fallback(
            messages,
            temperature=get_llm_temperature(),
            json_mode=True,
        )

        if not result_text:
            if attempt < 2:
                time.sleep(1)
                continue
            return []

        logger.info(f"LLM raw (попытка {attempt+1}): {result_text[:200]}")

        parsed_list = extract_json_from_llm(result_text)
        validated = []
        for item in parsed_list:
            model = validate_llm_response(item)
            if model is not None:
                validated.append(model.model_dump(mode="json"))
            elif item.get("action"):
                validated.append(item)

        if validated:
            if chat_id is not None:
                add_user_message(chat_id, user_query)
            logger.info(f"LLM actions: {len(validated)}")
            # ─── Save to LRU Cache ───
            _route_cache.set(user_query, validated)
            return validated
            
        # Если ответ невалидный, добавляем умное наставление для следующей попытки
        if attempt < 2:
            logger.warning(f"Попытка {attempt+1} вернула невалидный JSON. Запуск авто-ретрая...")
            messages.append({"role": "assistant", "content": result_text})
            messages.append({
                "role": "user",
                "content": "ВАЖНО: Предыдущий ответ был невалидным или не содержал правильного поля 'action'. "
                           "Убедись, что возвращаешь валидный JSON с корректной структурой и обязательными полями. "
                           "Не пиши никакого лишнего текста, только JSON."
            })
            time.sleep(1)

    return []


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
