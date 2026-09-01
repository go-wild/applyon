import unittest

from app.strategy import build_search_queries, build_search_strategy, hard_strategy_filter, normalize_remote_only, query_matches_job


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

    def test_real_preferences_do_not_turn_yes_into_a_role(self):
        strategy = build_search_strategy({
            "profile": {"languages": [{"language": "English", "level": "B1"}]},
            "preferences": {
                "target_roles": "Project manager, operation manager, assistant",
                "adjacent_roles": "да",
                "work_geography": "любые страны",
            },
            "verified_facts": [],
        })
        self.assertEqual(strategy["adjacent_roles"], [])
        self.assertEqual(strategy["allowed_locations"], [])
        self.assertEqual(strategy["languages"], ["English"])

    def test_role_query_requires_all_role_concepts_in_title(self):
        query = {"role": "Project Manager"}
        self.assertTrue(query_matches_job({"title": "Senior Project Manager", "description": ""}, query))
        self.assertFalse(query_matches_job({"title": "Sales Manager", "description": "Project coordination"}, query))
        self.assertFalse(query_matches_job({"title": "Operations Manager", "description": ""}, query))

    def test_explicit_salary_floor_is_conservative(self):
        strategy = {"salary_constraints": "1000 USD"}
        allowed, reason = hard_strategy_filter(strategy, {"title": "Coordinator", "salary_text": "800 USD"})
        self.assertFalse(allowed)
        self.assertEqual(reason, "SALARY_CONFLICT")
        allowed, _ = hard_strategy_filter(strategy, {"title": "Coordinator", "salary_text": None})
        self.assertTrue(allowed)

    def test_remote_work_formats_are_normalized_without_false_unknown(self):
        for value in ("удаленная работа", "только удаленно", "remote", "fully remote"):
            self.assertIs(normalize_remote_only(value), True)
            self.assertIs(build_search_strategy({"profile": {}, "preferences": {"work_format": value}, "verified_facts": []})["remote_only"], True)
        for value in ("гибрид", "офис", "hybrid / office"):
            self.assertIs(normalize_remote_only(value), False)
            self.assertIs(build_search_strategy({"profile": {}, "preferences": {"work_format": value}, "verified_facts": []})["remote_only"], False)
        self.assertIsNone(normalize_remote_only("не решил"))
        self.assertIsNone(build_search_strategy({"profile": {}, "preferences": {}, "verified_facts": []})["remote_only"])


if __name__ == "__main__":
    unittest.main()
