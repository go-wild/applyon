import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost/test")
sys.path.insert(0, str(Path(__file__).parents[1]))

from app import main


class OpenRouterWrapperTests(unittest.TestCase):
    def test_max_tokens_reaches_openrouter_request(self):
        calls = []

        class Completions:
            def create(self, **kwargs):
                calls.append(kwargs)
                return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"ok": true}'))])

        client = SimpleNamespace(chat=SimpleNamespace(completions=Completions()))
        result = main.call_openrouter_with_retry(client, model="test", messages=[], temperature=0.0, max_tokens=123)
        self.assertEqual(result.choices[0].message.content, '{"ok": true}')
        self.assertEqual(calls[0]["max_tokens"], 123)
