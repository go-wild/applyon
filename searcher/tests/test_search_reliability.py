import os
import sys
import threading
import time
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
    def test_dedupe_uses_external_url_and_normalized_job_keys(self):
        jobs = [
            ({"source": "a", "external_id": "1", "source_url": "https://jobs.test/1?utm_source=x", "company": "Acme", "title": "Project Manager", "location": "Remote"}, "a"),
            ({"source": "b", "external_id": "other", "source_url": "https://jobs.test/1", "company": "Different", "title": "Different", "location": "Office"}, "b"),
            ({"source": "c", "external_id": "3", "company": " Acme ", "title": "Project   Manager", "location": "Remote"}, "c"),
        ]
        self.assertEqual(len(main.dedupe_jobs(jobs)), 1)

    def test_priority_ordering_is_deterministic(self):
        candidate = {"preferences": {"target_roles": "Project Manager"}}
        preferred = {"title": "Project Manager", "description": "Remote", "salary_text": "$100", "published_at": "2026-08-31T00:00:00+00:00"}
        other = {"title": "Assistant", "description": "Onsite", "published_at": "2026-01-01T00:00:00+00:00"}
        self.assertGreater(main.cheap_priority_score(candidate, preferred), main.cheap_priority_score(candidate, other))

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

    def test_usage_metrics_are_read_from_provider_response(self):
        response = SimpleNamespace(usage=SimpleNamespace(prompt_tokens=120, completion_tokens=30, total_tokens=150))
        self.assertEqual(main._usage_tokens(response), (120, 30, 150))

    def test_usage_cost_uses_configurable_model_pricing(self):
        original = main.LLM_MODEL_PRICING
        try:
            main.LLM_MODEL_PRICING = {"test-model": {"input_per_1m": 2, "output_per_1m": 4}}
            self.assertAlmostEqual(main._usage_cost("test-model", 500_000, 250_000), 2.0)
        finally:
            main.LLM_MODEL_PRICING = original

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

    def test_show_is_persisted_before_run_finishes_and_candidate_is_scoped(self):
        job = {"source": "test", "external_id": "good", "title": "Good"}
        source = {"name": "test", "status": "ACTIVE", "adapter": SimpleNamespace(fetch=lambda _url: [job])}
        progress = Mock()
        save = Mock()
        with patch.object(main, "get_candidate", return_value={"id": 7, "profile": {}, "preferences": {}, "verified_facts": []}) as get_candidate, \
             patch.object(main, "selected_sources", return_value=[source]), \
             patch.object(main, "update_run_progress", progress), \
             patch.object(main, "prefilter_vacancy", return_value={"decision": "PASS_TO_AI"}), \
             patch.object(main, "upsert_vacancy", return_value=(70, True)), \
             patch.object(main, "existing_match", return_value=False), \
             patch.object(main, "analyze_match", return_value={"decision": "APPLY", "match_score": 90}), \
             patch.object(main, "save_match", save), \
             patch.object(main, "feed_eligible", return_value=True):
            main.process_run(11, 7)

        get_candidate.assert_called_once_with(7)
        save.assert_called_once_with(7, 70, {"decision": "APPLY", "match_score": 90})
        progress_calls = progress.call_args_list
        self.assertTrue(any(call.args[1]["SHOW"] == 1 and call.kwargs.get("finish") is not True for call in progress_calls))

    def test_ai_analysis_runs_concurrently(self):
        jobs = [{"source": "test", "external_id": str(i), "title": f"Job {i}"} for i in range(4)]
        source = {"name": "test", "status": "ACTIVE", "adapter": SimpleNamespace(fetch=lambda _url: jobs)}
        lock = threading.Lock()
        active = 0
        maximum = 0

        def analyze(_candidate, _job):
            nonlocal active, maximum
            with lock:
                active += 1
                maximum = max(maximum, active)
            time.sleep(0.03)
            with lock:
                active -= 1
            return {"decision": "SKIP", "match_score": 70}

        with patch.object(main, "get_candidate", return_value={"id": 1, "profile": {}, "preferences": {}, "verified_facts": []}), \
             patch.object(main, "selected_sources", return_value=[source]), patch.object(main, "update_run_progress"), \
             patch.object(main, "prefilter_vacancy", return_value={"decision": "PASS_TO_AI"}), \
             patch.object(main, "upsert_vacancy", side_effect=[(i, True) for i in range(4)]), \
             patch.object(main, "existing_match", return_value=False), patch.object(main, "analyze_match", side_effect=analyze), \
             patch.object(main, "save_match"), patch.object(main, "feed_eligible", return_value=False), \
             patch.object(main, "AI_CONCURRENCY", 4):
            main.process_run(12, 1)
        self.assertGreater(maximum, 1)

    def test_common_feed_is_fetched_once_and_duplicates_do_not_reach_ai(self):
        job = {"source": "test", "external_id": "1", "title": "Project Manager", "location": "Remote"}
        source = {"name": "test", "status": "ACTIVE", "adapter": SimpleNamespace(fetch=lambda _url: [job, job])}
        analyze = Mock(return_value={"decision": "SKIP", "match_score": 70})
        progress = Mock()
        with patch.object(main, "get_candidate", return_value={"id": 1, "profile": {}, "preferences": {}, "verified_facts": [], "search_strategy": {"target_roles": ["Project Manager"]}}), \
             patch.object(main, "selected_sources", return_value=[source]), patch.object(main, "update_run_progress", progress), \
             patch.object(main, "prefilter_vacancy", return_value={"decision": "PASS_TO_AI"}), \
             patch.object(main, "upsert_vacancy", return_value=(1, True)), patch.object(main, "existing_match", return_value=False), \
             patch.object(main, "analyze_match", analyze), patch.object(main, "save_match"), patch.object(main, "feed_eligible", return_value=False):
            main.process_run(14, 1)
        analyze.assert_called_once()
        final_stats = progress.call_args.args[1]
        self.assertEqual(final_stats["fetched"], 1)

    def test_source_failure_does_not_stop_other_sources(self):
        good_job = {"source": "good", "external_id": "1", "title": "Good"}
        sources = [
            {"name": "bad", "status": "ACTIVE", "adapter": SimpleNamespace(fetch=lambda _url: (_ for _ in ()).throw(RuntimeError("source down")))},
            {"name": "good", "status": "ACTIVE", "adapter": SimpleNamespace(fetch=lambda _url: [good_job])},
        ]
        progress = Mock()
        with patch.object(main, "get_candidate", return_value={"id": 1, "profile": {}, "preferences": {}, "verified_facts": []}), \
             patch.object(main, "selected_sources", return_value=sources), patch.object(main, "update_run_progress", progress), \
             patch.object(main, "prefilter_vacancy", return_value={"decision": "PREFILTER_SKIP"}), \
             patch.object(main, "upsert_vacancy"), patch.object(main, "existing_match"), patch.object(main, "analyze_match"), \
             patch.object(main, "save_match"):
            main.process_run(13, 1)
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

    def test_interrupted_runs_are_closed_on_searcher_restart(self):
        cursor = Mock()
        cursor.rowcount = 1
        connection = Mock()
        connection.__enter__ = Mock(return_value=connection)
        connection.__exit__ = Mock(return_value=False)
        connection.cursor.return_value.__enter__ = Mock(return_value=cursor)
        connection.cursor.return_value.__exit__ = Mock(return_value=False)
        with patch.object(main.psycopg, "connect", return_value=connection):
            self.assertEqual(main.mark_interrupted_runs(), 1)
        sql = cursor.execute.call_args.args[0]
        self.assertIn("current_step='interrupted'", sql)
        self.assertIn("WHERE status='running'", sql)
        connection.commit.assert_called_once()


if __name__ == "__main__":
    unittest.main()
