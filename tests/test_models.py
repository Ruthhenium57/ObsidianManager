"""Unit tests for models validation in models.py using standard unittest."""
import unittest
import sys
import os

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from models import validate_llm_response


class TestModels(unittest.TestCase):

    def test_validate_reminder_action(self):
        data = {
            "action": "add_reminder",
            "text": "Позвонить боссу",
            "raw_time": "через 15 минут",
            "reply": "Напомню!"
        }
        model = validate_llm_response(data)
        self.assertIsNotNone(model)
        self.assertEqual(model.action, "add_reminder")
        self.assertEqual(model.text, "Позвонить боссу")
        self.assertEqual(model.raw_time, "через 15 минут")

    def test_validate_bookmark_action(self):
        data = {
            "action": "add_bookmark",
            "url": "https://openai.com",
            "title": "OpenAI",
            "description": "ИИ стартап",
            "tags": ["#ai", "#dev"],
            "category": "Инструменты",
            "reply": "Сохранил!"
        }
        model = validate_llm_response(data)
        self.assertIsNotNone(model)
        self.assertEqual(model.action, "add_bookmark")
        self.assertEqual(model.url, "https://openai.com")
        self.assertEqual(model.category, "Инструменты")

    def test_validate_book_action(self):
        data = {
            "action": "add_book",
            "title": "Гарри Поттер",
            "author": "Роулинг",
            "status": "Читаю",
            "rating": 9,
            "review": "Супер!",
            "genre": "Фэнтези",
            "tags": ["#книги"],
            "reply": "Добавил!"
        }
        model = validate_llm_response(data)
        self.assertIsNotNone(model)
        self.assertEqual(model.action, "add_book")
        self.assertEqual(model.title, "Гарри Поттер")
        self.assertEqual(model.rating, 9)

    def test_validate_habit_log_action(self):
        data = {
            "action": "log_habit",
            "habit": "Спорт",
            "reply": "Красава!"
        }
        model = validate_llm_response(data)
        self.assertIsNotNone(model)
        self.assertEqual(model.action, "log_habit")
        self.assertEqual(model.habit, "Спорт")

    def test_validate_invalid_action(self):
        data = {
            "action": "add_task",
            # missing task_text
            "reply": "Ошибка!"
        }
        model = validate_llm_response(data)
        self.assertIsNone(model)


if __name__ == "__main__":
    unittest.main()
