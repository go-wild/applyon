import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost/test")
sys.path.insert(0, str(Path(__file__).parents[1]))

from app.candidate_context import build_candidate_search_context, build_search_request


class CandidateContextTests(unittest.TestCase):
    def test_context_is_candidate_specific(self):
        first = {"id": 1, "profile": {"roles": ["Project Coordinator"]}, "preferences": {"remote_only": True}}
        second = {"id": 2, "profile": {"roles": ["Finance Assistant"]}, "preferences": {"remote_only": False}}
        first_context = build_candidate_search_context(first)
        second_context = build_candidate_search_context(second)
        self.assertEqual(first_context["candidate_id"], 1)
        self.assertEqual(second_context["candidate_id"], 2)
        self.assertEqual(first_context["effective_strategy"]["target_roles"], ["Project Coordinator"])
        self.assertEqual(second_context["effective_strategy"]["target_roles"], ["Finance Assistant"])
        self.assertTrue(first_context["effective_strategy"]["remote_only"])
        self.assertFalse(second_context["effective_strategy"]["remote_only"])

    def test_unknown_remote_stays_unknown(self):
        context = build_candidate_search_context({"id": 3, "profile": {}, "preferences": {}})
        self.assertIsNone(context["effective_strategy"]["remote_only"])

    def test_request_is_explicit_and_does_not_invent_role(self):
        context = build_candidate_search_context(
            {"id": 4, "profile": {"roles": ["Operations Coordinator"]}, "preferences": {}},
            {"text": "Find remote jobs in Vietnam", "overrides": {"remote_only": True, "geography": ["Vietnam"], "salary_min": 800}},
        )
        strategy = context["effective_strategy"]
        self.assertEqual(strategy["target_roles"], ["Operations Coordinator"])
        self.assertTrue(strategy["remote_only"])
        self.assertEqual(strategy["allowed_locations"], ["Vietnam"])
        self.assertEqual(strategy["salary_constraints"], 800.0)
        self.assertEqual(context["request"]["text"], "Find remote jobs in Vietnam")

    def test_invalid_request_values_are_ignored(self):
        request = build_search_request({"overrides": {"remote_only": "not specified", "salary_min": "unknown", "salary_type": "bonus"}})
        self.assertEqual(request, {"text": None, "overrides": {}})


if __name__ == "__main__":
    unittest.main()
