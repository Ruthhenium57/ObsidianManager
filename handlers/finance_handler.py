"""
Обработчик финансовых операций (finance).
"""
import time
import logging

from config import get_vault_path
from handler_registry import register
from utils.currency import convert_to_byn
from utils.file_helpers import append_to_file, full_path

logger = logging.getLogger(__name__)


@register("finance")
def handle_finance(data: dict, **kwargs) -> tuple[bool, str | None]:
    """
    Создаёт финансовую запись с inline Dataview полями.
    Валидирует сумму > 0.
    
    Возвращает (success, target_file_or_none).
    """
    fin_type = data.get("fin_type", "Расход")
    category = data.get("category", "Прочее")
    amount = float(data.get("amount", 0))
    currency = str(data.get("currency", "BYN")).upper()
    counterparty = data.get("counterparty", "")
    description = data.get("description", "")

    # Валидация суммы
    if amount <= 0:
        logger.warning(f"Финансовая операция с нулевой суммой отклонена: {description}")
        return False, None

    # Конвертация в BYN
    byn_amount = convert_to_byn(amount, currency)

    # Определяем тип чекбокса
    is_open = fin_type in ["Дал_в_долг", "Взял_в_долг", "Рассрочка", "Подписка"]
    checkbox = "- [ ]" if is_open else "- [x]"

    # Строка контрагента
    cp_str = f"[person:: {counterparty}] " if counterparty else ""
    today = time.strftime("%Y-%m-%d")

    # Собираем запись
    task_line = (
        f"{checkbox} 💸 {description} "
        f"[amount:: {amount}] [currency:: {currency}] [byn:: {byn_amount}] "
        f"[type:: {fin_type}] [category:: {category}] "
        f"{cp_str}#finance 📅 {today}"
    )

    # Записываем
    file_path = full_path("01_Finance.md")
    success = append_to_file(file_path, task_line)

    if success:
        logger.info(f"Финансы: {amount} {currency} -> {byn_amount} BYN ({fin_type}: {description})")
        return True, "01_Finance.md"
    else:
        return False, None


def get_finance_summary() -> str:
    """Формирует текстовую сводку финансов за текущий месяц."""
    from utils.file_helpers import get_recent_finance

    records = get_recent_finance(limit=100)
    if not records:
        return "📊 Нет финансовых записей."

    income = 0.0
    expense = 0.0
    lent = 0.0
    borrowed = 0.0
    current_month = time.strftime("%Y-%m")

    for r in records:
        try:
            byn = float(r.get("byn", 0))
            ftype = r.get("type", "")
            if ftype == "Доход":
                income += byn
            elif ftype in ("Расход", "Рассрочка", "Подписка"):
                expense += byn
            elif ftype == "Дал_в_долг":
                lent += byn
            elif ftype == "Взял_в_долг":
                borrowed += byn
        except (ValueError, TypeError):
            continue

    # Баланс на руках (доступный кэш)
    balance = (income + borrowed) - (expense + lent)
    sign = "+" if balance >= 0 else ""

    lines = [
        "💰 *Финансовая сводка (текущий месяц)*",
        f"🟢 Доходы: {income:.2f} BYN",
        f"🔴 Расходы: {expense:.2f} BYN",
    ]
    if lent > 0:
        lines.append(f"🤝 Дано в долг: {lent:.2f} BYN")
    if borrowed > 0:
        lines.append(f"💸 Взято в долг: {borrowed:.2f} BYN")
        
    lines.extend([
        f"📊 Баланс на руках: {sign}{balance:.2f} BYN",
        "",
        f"_Записей: {len(records)}_"
    ])
    return "\n".join(lines)
