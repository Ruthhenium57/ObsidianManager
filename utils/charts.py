"""
Charts Utility — генерация графиков через matplotlib в non-GUI режиме.
Обеспечивает премиальный дизайн (пастельные тона, чёткие шрифты, минималистичные лейблы).
"""
import os
import time
import logging
import matplotlib
matplotlib.use('Agg') # Фоновый режим без GUI
import matplotlib.pyplot as plt

logger = logging.getLogger(__name__)

# Гармоничная современная пастельная цветовая палитра
_CATEGORY_COLORS = {
    "Еда": "#ff8b94",             # Розовый коралл
    "Транспорт": "#a8e6cf",       # Мятный зеленый
    "Подписки/Софт": "#dcedc1",   # Фисташковый
    "Техника": "#ffd3b6",         # Нежный персик
    "Спорт/Здоровье": "#ffaaa5",  # Светлый лосось
    "Хобби/Игры": "#b39ddb",      # Лавандовый
    "Переводы": "#fff9c4",        # Лимонный пастельный
    "Прочее": "#cfd8dc",          # Серо-голубой
}
_DEFAULT_COLOR = "#b0bec5"        # Нейтральный серый


def generate_expense_pie_chart(category_sums: dict[str, float], output_dir: str) -> str | None:
    """
    Генерирует круговую диаграмму расходов по категориям.
    
    Args:
        category_sums: Словарь {Категория: Сумма}
        output_dir: Абсолютный путь к папке сохранения (например, temp)
        
    Returns:
        Абсолютный путь к сохранённому файлу PNG или None.
    """
    if not category_sums:
        logger.warning("Нет данных для круговой диаграммы")
        return None
        
    os.makedirs(output_dir, exist_ok=True)
    
    # Фильтруем категории с нулевым балансом
    active_sums = {k: v for k, v in category_sums.items() if v > 0}
    if not active_sums:
        logger.warning("Все суммы расходов равны нулю")
        return None
        
    labels = list(active_sums.keys())
    sizes = list(active_sums.values())
    colors = [_CATEGORY_COLORS.get(label, _DEFAULT_COLOR) for label in labels]
    
    # Премиальный минималистичный стиль графика
    plt.figure(figsize=(7, 5), facecolor='#ffffff')
    
    # Добавляем "пончик" стиль (donut chart)
    wedges, texts, autotexts = plt.pie(
        sizes,
        labels=labels,
        colors=colors,
        autopct='%1.1f%%',
        startangle=140,
        pctdistance=0.82,
        wedgeprops=dict(width=0.35, edgecolor='#ffffff', linewidth=2)
    )
    
    # Стилизация шрифтов
    plt.setp(texts, size=10, weight="bold", color="#37474f")
    plt.setp(autotexts, size=9, weight="bold", color="#263238")
    
    plt.title("Распределение расходов по категориям (BYN)", fontsize=13, weight="bold", color="#263238", pad=20)
    plt.tight_layout()
    
    # Сохраняем файл с уникальным именем
    filename = f"expense_pie_{int(time.time())}.png"
    filepath = os.path.join(output_dir, filename)
    
    try:
        plt.savefig(filepath, dpi=180, facecolor='#ffffff', bbox_inches='tight')
        plt.close()
        logger.info(f"Диаграмма расходов успешно сохранена в: {filepath}")
        return filepath
    except Exception as e:
        logger.error(f"Не удалось сгенерировать круговую диаграмму: {e}")
        plt.close()
        return None
