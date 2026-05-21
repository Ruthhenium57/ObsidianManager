# -*- coding: utf-8 -*-
import sys
sys.path.insert(0, '.')
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

from models import validate_llm_response

print("=== START ACTION SANITIZE TEST ===")

# Test case 1: Action with leading/trailing colons
data_1 = {
    "action": ":finance",
    "fin_type": "Расход",
    "category": "Еда",
    "amount": 4.13,
    "currency": "BYN",
    "counterparty": "",
    "description": "Кофе",
    "reply": "Записал трату 4.13 BYN на кофе."
}

validated_1 = validate_llm_response(data_1)
assert validated_1 is not None, "Failed to validate action with leading colon!"
assert validated_1.action == "finance", f"Action was not sanitized! Found: {validated_1.action}"
print("Test 1 (leading colon) -> PASSED")

# Test case 2: Action with trailing colon and spaces
data_2 = {
    "action": "  add_task:  ",
    "task_text": "Купить хлеб",
    "target_file": "00_Inbox.md",
    "reply": "Добавил задачу."
}

validated_2 = validate_llm_response(data_2)
assert validated_2 is not None, "Failed to validate action with spaces and trailing colon!"
assert validated_2.action == "add_task", f"Action was not sanitized! Found: {validated_2.action}"
print("Test 2 (spaces & trailing colon) -> PASSED")

print("=== ALL ACTION SANITIZE TESTS PASSED ===")
