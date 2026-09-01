import unittest

from app.strategy import build_search_queries, build_search_strategy, hard_strategy_filter


class StrategyTests(unittest.TestCase):
    def test_strategy_uses_explicit_profile_only(self):
        strategy = build_search_strategy({"profile": {"target_roles": ["Project Coordinator"]}, "preferences": {}, "verified_facts": []})
        self.assertEqual(strategy["target_roles"], ["Project Coordinator"])
        self.assertEqual(strategy["adjacent_roles"], [])
        self.assertEqual(strategy["languages"], [])

    def test_candidates_produce_different_queries(self):
        first = build_search_strategy({"profile": {}, "preferences": {"target_roles": "Project Coordinator"}, "verified_facts": []})
        second = build_search_strategy({"profile": {}, "preferences": {"target_roles": "Compliance Specialist"}, "verified_facts": []})
        self.assertNotEqual(build_search_queries(first), build_search_queries(second))

    def test_target_branches_precede_adjacent_and_broader(self):
        strategy = {"target_roles": ["Project Manager"], "adjacent_roles": ["Operations Manager"], "broader_roles": ["Coordinator"]}
        queries = build_search_queries(strategy)
        self.assertEqual([item["branch"] for item in queries], ["target", "adjacent", "broader"])

    def test_hard_constraints_are_applied_only_when_explicit(self):
        strategy = {"remote_only": True, "allowed_locations": ["Germany"], "excluded_roles": ["sales"], "negative_keywords": []}
        allowed, reason = hard_strategy_filter(strategy, {"title": "Project Manager", "location": "", "description": ""})
        self.assertTrue(allowed)
        allowed, reason = hard_strategy_filter(strategy, {"title": "Sales Manager", "location": "", "description": ""})
        self.assertFalse(allowed)
        self.assertEqual(reason, "EXCLUDED_ROLE")

    def test_fallback_queries_are_ordered(self):
        strategy = {"target_roles": ["Target"], "adjacent_roles": ["Adjacent"], "broader_roles": ["Broader"]}
        queries = build_search_queries(strategy, max_queries=3)
        self.assertEqual([item["role"] for item in queries], ["Target", "Adjacent", "Broader"])


if __name__ == "__main__":
    unittest.main()
