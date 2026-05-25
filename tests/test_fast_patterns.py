"""Unit tests for utils/fast_patterns.py using standard unittest."""
import unittest
import sys
import os

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from utils.fast_patterns import match_fast_patterns


class TestFastPatterns(unittest.TestCase):

    def test_finance_income(self):
        res = match_fast_patterns("+500 зарплата")
        self.assertIsNotNone(res)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["action"], "finance")
        self.assertEqual(res[0]["fin_type"], "Доход")
        self.assertEqual(res[0]["category"], "Прочее")
        self.assertEqual(res[0]["amount"], 500.0)
        self.assertEqual(res[0]["description"], "зарплата")

    def test_finance_expense(self):
        res = match_fast_patterns("-15.50 кофе с пирожным")
        self.assertIsNotNone(res)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["action"], "finance")
        self.assertEqual(res[0]["fin_type"], "Расход")
        self.assertEqual(res[0]["category"], "Еда")
        self.assertEqual(res[0]["amount"], 15.50)
        self.assertEqual(res[0]["description"], "кофе с пирожным")

    def test_task_match(self):
        res = match_fast_patterns("задача: Купить подарки друзьям")
        self.assertIsNotNone(res)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["action"], "add_task")
        self.assertEqual(res[0]["task_text"], "Купить подарки друзьям")

    def test_reminder_match_relative(self):
        res = match_fast_patterns("напомни позвонить маме через 2 часа")
        self.assertIsNotNone(res)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["action"], "add_reminder")
        self.assertEqual(res[0]["text"], "позвонить маме")
        self.assertEqual(res[0]["raw_time"], "через 2 часа")

    def test_reminder_match_time(self):
        res = match_fast_patterns("не забыть купить молоко в 18:30")
        self.assertIsNotNone(res)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["action"], "add_reminder")
        self.assertEqual(res[0]["text"], "купить молоко")
        self.assertEqual(res[0]["raw_time"], "в 18:30")

    def test_no_match(self):
        res = match_fast_patterns("какая сегодня погода?")
        self.assertIsNone(res)


if __name__ == "__main__":
    unittest.main()
