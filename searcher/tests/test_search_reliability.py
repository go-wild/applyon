import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost/test")
sys.path.insert(0, str(Path(__file__).parents[1]))

from app import main  # noqa: E402


class Retryable429(Exception):
    status_code = 429


class FakeCompletion:
    def __init__(self, error=None, content=None):
        self.error = error
        self.content = content
        self.calls = 0

    def create(self, **_kwargs):
        self.calls += 1
        if self.error:
            raise self.error
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=self.content))])


class SearchReliabilityTests(unittest.TestCase):
    def test_hanging_ai_is_bounded_by_timeout_retries(self):
        completion = FakeCompletion(error=TimeoutError("provider timed out"))
        client = SimpleNamespace(chat=SimpleNamespace(completions=completion))
        with patch.object(main, "AI_MAX_RETRIES", 2), patch.object(main.time, "sleep"):
            with self.assertRaises(TimeoutError):
                main.call_openrouter_with_retry(client, model="test", messages=[], temperature=0)
        self.assertEqual(completion.calls, 3)

    def test_openrouter_client_has_explicit_timeout_and_no_builtin_retries(self):
        client = SimpleNamespace()
        response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"decision":"SKIP","match_score":10}'))])
        with patch.object(main, "OPENROUTER_API_KEY", "test-key"), \
             patch.object(main, "OpenAI", return_value=client) as openai, \
             patch.object(main, "call_openrouter_with_retry", return_value=response):
            main.analyze_match({"profile": {}, "preferences": {}, "verified_facts": []}, {"title": "Test"})
        self.assertEqual(openai.call_args.kwargs["timeout"], main.AI_TIMEOUT_SECONDS)
        self.assertEqual(openai.call_args.kwargs["max_retries"], 0)

    def test_repeated_429_is_bounded(self):
        completion = FakeCompletion(error=Retryable429("rate limited"))
        client = SimpleNamespace(chat=SimpleNamespace(completions=completion))
        with patch.object(main, "AI_MAX_RETRIES", 3), patch.object(main.time, "sleep"):
            with self.assertRaises(Retryable429):
                main.call_openrouter_with_retry(client, model="test", messages=[], temperature=0)
        self.assertEqual(completion.calls, 4)

    def test_empty_or_malformed_ai_response_is_a_vacancy_error(self):
        with self.assertRaisesRegex(RuntimeError, "empty response"):
            main.parse_ai_response(SimpleNamespace(choices=[]))
        response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="not json"))])
        with self.assertRaisesRegex(RuntimeError, "non-JSON"):
            main.parse_ai_response(response)

    def test_one_vacancy_failure_does_not_stop_run(self):
        jobs = [
            {"source": "test", "external_id": "bad", "title": "Bad"},
            {"source": "test", "external_id": "good", "title": "Good"},
        ]
        source = {"name": "test", "status": "ACTIVE", "adapter": SimpleNamespace(fetch=lambda _url: jobs)}
        progress = Mock()
        with patch.object(main, "get_candidate", return_value={"id": 1, "profile": {}, "preferences": {}, "verified_facts": []}), \
             patch.object(main, "selected_sources", return_value=[source]), \
             patch.object(main, "update_run_progress", progress), \
             patch.object(main, "prefilter_vacancy", return_value={"decision": "PASS_TO_AI"}), \
             patch.object(main, "upsert_vacancy", side_effect=[(1, True), (2, True)]), \
             patch.object(main, "existing_match", return_value=False), \
             patch.object(main, "analyze_match", side_effect=[RuntimeError("one vacancy failed"), {"decision": "APPLY", "match_score": 90}]), \
             patch.object(main, "save_match"), \
             patch.object(main, "feed_eligible", return_value=True):
            main.process_run(10, 1)

        final_stats = progress.call_args.args[1]
        self.assertEqual(final_stats["analyzed"], 1)
        self.assertEqual(len(final_stats["errors"]), 1)
        self.assertEqual(progress.call_args.kwargs["status"], "done")

    def test_stale_run_is_marked_failed(self):
        cursor = Mock()
        cursor.rowcount = 2
        connection = Mock()
        connection.__enter__ = Mock(return_value=connection)
        connection.__exit__ = Mock(return_value=False)
        connection.cursor.return_value.__enter__ = Mock(return_value=cursor)
        connection.cursor.return_value.__exit__ = Mock(return_value=False)
        with patch.object(main.psycopg, "connect", return_value=connection):
            self.assertEqual(main.mark_stale_runs(), 2)
        sql = cursor.execute.call_args.args[0]
        self.assertIn("status='failed'", sql)
        self.assertIn("last_progress_at", sql)
        connection.commit.assert_called_once()


if __name__ == "__main__":
    unittest.main()
