import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost/test")
sys.path.insert(0, str(Path(__file__).parents[1]))

from app.candidate_context import build_candidate_search_context, build_search_request, compact_analysis_context, compact_planner_context, compact_planner_feedback, compact_text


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

    def test_planner_context_is_compact_and_bounded(self):
        context = build_candidate_search_context({
            "id": 1,
            "profile": {
                "roles": [f"Role {i}" for i in range(30)],
                "skills": [f"Skill {i}" for i in range(40)],
                "work_experience": [{"title": "Coordinator", "responsibilities": ["x" * 500 for _ in range(10)]} for _ in range(10)],
            },
            "preferences": {},
        })
        compact = compact_planner_context(context)
        self.assertLessEqual(len(compact["roles"]), 12)
        self.assertLessEqual(len(compact["skills"]), 20)
        self.assertLessEqual(len(compact["experience"]), 8)
        self.assertTrue(all(len(item["responsibilities"]) <= 5 for item in compact["experience"]))
        self.assertTrue(all(len(value) <= 240 for item in compact["experience"] for value in item["responsibilities"]))

    def test_planner_feedback_does_not_include_full_jobs(self):
        compact = compact_planner_feedback({
            "source": "remotive", "total_found": 100,
            "jobs": [{"description": "secretly large"} for _ in range(100)],
            "top_samples": [{"title": "Coordinator", "source_url": "https://example.test/job"}],
            "quality_reasons": ["weak"],
        })
        self.assertNotIn("jobs", compact)
        self.assertEqual(compact["top_samples"][0]["title"], "Coordinator")

    def test_analysis_context_keeps_verified_facts_and_bounds_description(self):
        candidate = {
            "profile": {"roles": ["Project Coordinator"]},
            "preferences": {"remote_only": True, "minimum_income": "800 USD", "excluded_roles": ["sales"]},
            "verified_facts": [{"key": "language", "value": "English B1", "source": "resume"}] * 100,
        }
        compact = compact_analysis_context(candidate)
        self.assertEqual(compact["preferences"]["remote_only"], True)
        self.assertEqual(len(compact["verified_facts"]), 40)
        value = compact_text("a" * 10000, 1000)
        self.assertLessEqual(len(value), 1025)
        self.assertIn("[truncated]", value)


if __name__ == "__main__":
    unittest.main()
