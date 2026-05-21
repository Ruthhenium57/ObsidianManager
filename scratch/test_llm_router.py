# -*- coding: utf-8 -*-
import sys
sys.path.insert(0, '.')
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

from llm_router import extract_json_from_llm, route_query
from unittest.mock import patch

print("=== START LLM ROUTER TEST ===")

# Mock the _call_with_fallback to return a string with an empty action
mock_response = '{"action": ": "}'

with patch('llm_router._call_with_fallback', return_value=mock_response):
    validated = route_query("test query")
    print("Validated actions:", validated)
    assert len(validated) == 0, f"Expected 0 actions, got {len(validated)}"

print("=== ALL LLM ROUTER TESTS PASSED ===")
