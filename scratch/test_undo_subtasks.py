# -*- coding: utf-8 -*-
import os
import sys

# Ensure root of the project is in path
sys.path.insert(0, '.')
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

import utils.audit as audit
from utils.file_helpers import full_path

# Override the database path to use a test database
audit._DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_undo_audit.db")

print("=== START UNDO SUBTASKS TEST ===")

# 1. Initialize clean test database
if os.path.exists(audit._DB_PATH):
    os.remove(audit._DB_PATH)
audit.init_db()

# 2. Setup mock vault file
test_file = "test_inbox.md"
test_filepath = full_path(test_file)

# Ensure the directories exist
os.makedirs(os.path.dirname(test_filepath), exist_ok=True)

# Write initial content to mock file
initial_content = """# My Inbox

- [ ] Existing task
"""
with open(test_filepath, "w", encoding="utf-8") as f:
    f.write(initial_content)

# 3. Add a new task with subtasks (simulate handle_add_task output)
task_text = "Купить кофе"
task_line = "- [ ] Купить кофе 📅 2026-05-22 #task"
subtask_1 = "    - [ ] Взять капучино"
subtask_2 = "    - [ ] Попросить корицу"

content_to_write = f"\n{task_line}\n{subtask_1}\n{subtask_2}\n"

with open(test_filepath, "a", encoding="utf-8") as f:
    f.write(content_to_write)

# Let's read and print current file state
with open(test_filepath, "r", encoding="utf-8") as f:
    print("File state BEFORE undo:")
    print(f.read())

# 4. Log the action in the test audit database
# Currently, main.py logs only the `task_text` under content for `add_task` action
row_id = audit.log_action(
    action="add_task",
    target=test_file,
    content=task_text,
    user_msg="Купи кофе и подзадачи взять капучино и попросить корицу"
)

# 5. Perform the undo
result_msg = audit.perform_undo_by_id(row_id)
print(f"Undo result message: {result_msg}")

# 6. Read and print file state AFTER undo
with open(test_filepath, "r", encoding="utf-8") as f:
    final_content = f.read()
    print("File state AFTER undo:")
    print(final_content)

# 7. Check assertions
# The file should be restored to initial_content (plus maybe whitespace but no remnants of the new task or subtasks)
lines_after = [line.strip() for line in final_content.splitlines() if line.strip()]
expected_lines = [line.strip() for line in initial_content.splitlines() if line.strip()]

print(f"Lines after undo: {lines_after}")
print(f"Expected lines: {expected_lines}")

assert lines_after == expected_lines, "Test FAILED! Subtasks or task lines were not completely removed!"
print("=== UNDO SUBTASKS TEST PASSED ===")

# Clean up
try:
    if os.path.exists(test_filepath):
        os.remove(test_filepath)
except Exception:
    pass

try:
    if os.path.exists(audit._DB_PATH):
        os.remove(audit._DB_PATH)
except Exception:
    pass
