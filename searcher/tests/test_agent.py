import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost/test")
sys.path.insert(0, str(Path(__file__).parents[1]))

from app.agent import AgentLimits, AgentSearchLoop
from app.main import _fallback_agent_plan, _role_evidence_priority, _sanitize_agent_plan, builtin_source_status, source_registry


def run_agent(plan, follow_up, jobs, evaluate, *, limits=None, save=None):
    saved = save or []
    loop = AgentSearchLoop(
        limits=limits or AgentLimits(max_steps=4, max_queries=4, max_inspected=10, max_ai_calls=10),
        initial_plan=lambda: plan,
        follow_up_plan=follow_up,
        search_source=lambda _hypothesis: jobs,
        inspect_vacancy=lambda job: job,
        evaluate_vacancy=evaluate,
        save_match=lambda job, result: saved.append((job, result)),
        is_strong_match=lambda result: result.get("decision") == "APPLY",
    )
    return loop.run(), saved


class AgentSearchTests(unittest.TestCase):
    def test_different_candidates_produce_different_agent_searches(self):
        first = {"source": "remotive", "role": "Project Coordinator", "query": "Project Coordinator"}
        second = {"source": "remotive", "role": "Compliance Specialist", "query": "Compliance Specialist"}
        seen = []
        for plan in ([first], [second]):
            AgentSearchLoop(
                limits=AgentLimits(max_steps=1, max_queries=1, max_inspected=1, max_ai_calls=1),
                initial_plan=lambda plan=plan: plan, follow_up_plan=lambda *_: [],
                search_source=lambda hypothesis: seen.append(hypothesis) or [], inspect_vacancy=lambda job: job,
                evaluate_vacancy=lambda job: {}, save_match=lambda *_: None, is_strong_match=lambda _: False,
            ).run()
        self.assertEqual([item["role"] for item in seen], ["Project Coordinator", "Compliance Specialist"])

    def test_agent_changes_query_after_poor_results(self):
        followups = []
        first = {"source": "remotive", "role": "Project Manager", "query": "Project Manager"}
        second = {"source": "himalayas", "role": "Operations Coordinator", "query": "Operations Coordinator"}
        stats, _ = run_agent([first], lambda previous, feedback: followups.append((previous, feedback)) or [second], [], lambda _: {"decision": "SKIP"})
        self.assertEqual(stats["queries"], 2)
        self.assertEqual(followups[0][0]["query"], "Project Manager")

    def test_planner_receives_rich_tool_result(self):
        feedback = []
        first = {"source": "remotive", "role": "Project Manager", "query": "Project Manager"}
        tool_result = {"source": "remotive", "query": "Project Manager", "filters": {"remote_only": True},
                       "total_found": 2, "top_samples": [{"title": "Project Manager"}],
                       "rejected_samples": [{"title": "Office Manager", "reason": "ONSITE_CONFLICT"}],
                       "quality_reasons": ["weak title relevance"], "source_quality": "weak", "jobs": []}
        run_agent([first], lambda previous, result: feedback.append(result) or [], tool_result,
                  lambda _: {"decision": "SKIP"})
        self.assertEqual(feedback[0]["top_samples"][0]["title"], "Project Manager")
        self.assertEqual(feedback[0]["source_quality"], "weak")

    def test_strong_match_is_saved_before_loop_finishes(self):
        jobs = [{"external_id": "1"}, {"external_id": "2"}]
        saved = []
        stats, saved = run_agent(
            [{"source": "remotive", "role": "Project Manager", "query": "Project Manager"}],
            lambda *_: [], jobs, lambda job: {"decision": "APPLY" if job["external_id"] == "1" else "SKIP"}, save=saved,
        )
        self.assertEqual(saved[0][0]["external_id"], "1")
        self.assertEqual(stats["strong_match_count"], 1)

    def test_limits_prevent_runaway_ai_calls(self):
        stats, saved = run_agent(
            [{"source": "remotive", "role": "Project Manager", "query": "Project Manager"}],
            lambda *_: [], [{"external_id": str(i)} for i in range(10)], lambda _: {"decision": "SKIP"},
            limits=AgentLimits(max_steps=1, max_queries=1, max_inspected=10, max_ai_calls=3),
        )
        self.assertEqual(stats["ai_calls"], 3)
        self.assertEqual(len(saved), 3)

    def test_only_ranked_head_per_query_reaches_ai(self):
        evaluated = []
        stats, _ = run_agent(
            [{"source": "remotive", "role": "Project Manager", "query": "Project Manager"}],
            lambda *_: [], [{"external_id": str(i)} for i in range(5)],
            lambda job: evaluated.append(job["external_id"]) or {"decision": "SKIP"},
            limits=AgentLimits(max_steps=1, max_queries=1, max_inspected=10, max_ai_calls=10, max_candidates_per_query=2),
        )
        self.assertEqual(evaluated, ["0", "1"])
        self.assertEqual(stats["inspected_count"], 2)

    def test_duplicate_external_ids_are_not_analyzed_twice(self):
        evaluated = []
        stats, _ = run_agent(
            [{"source": "remotive", "role": "Project Manager", "query": "Project Manager"}],
            lambda *_: [],
            [{"source": "remotive", "external_id": "same", "title": "Project Manager"},
             {"source": "remotive", "external_id": "same", "title": "Project Manager (updated)"}],
            lambda job: evaluated.append(job["title"]) or {"decision": "SKIP"},
            limits=AgentLimits(max_steps=1, max_queries=1, max_inspected=10, max_ai_calls=10),
        )
        self.assertEqual(evaluated, ["Project Manager"])
        self.assertEqual(stats["inspected_count"], 1)

    def test_duration_limit_stops_followups(self):
        stats, _ = run_agent(
            [{"source": "remotive", "role": "Project Manager", "query": "Project Manager"}],
            lambda *_: [{"source": "remotive", "role": "Operations", "query": "Operations"}],
            [], lambda _: {"decision": "SKIP"},
            limits=AgentLimits(max_steps=8, max_queries=8, max_inspected=1, max_ai_calls=1, max_duration_seconds=0),
        )
        self.assertEqual(stats["current_step"], "timeout")
        self.assertTrue(any("max duration" in error for error in stats["errors"]))

    def test_followup_plans_are_bounded(self):
        followups = []
        first = {"source": "remotive", "role": "Project Manager", "query": "Project Manager"}

        def next_plan(_previous, _feedback):
            followups.append(True)
            return [{"source": "remotive", "role": "Operations", "query": f"Operations {len(followups)}"}]

        stats, _ = run_agent(
            [first], next_plan, [], lambda _: {"decision": "SKIP"},
            limits=AgentLimits(max_steps=8, max_queries=8, max_inspected=1, max_ai_calls=1, max_followup_plans=2),
        )
        self.assertEqual(len(followups), 2)
        self.assertEqual(stats["followup_plans"], 2)

    def test_progress_reports_current_execution_step(self):
        events = []
        loop = AgentSearchLoop(
            limits=AgentLimits(max_steps=1, max_queries=1, max_inspected=1, max_ai_calls=1),
            initial_plan=lambda: [{"source": "remotive", "role": "Project Manager", "query": "Project Manager"}],
            follow_up_plan=lambda *_: [], search_source=lambda _: [], inspect_vacancy=lambda job: job,
            evaluate_vacancy=lambda _: {"decision": "SKIP"}, save_match=lambda *_: None,
            is_strong_match=lambda _: False, on_progress=lambda stats: events.append(stats["current_step"]),
        )
        loop.run()
        self.assertIn("planner", events)
        self.assertIn("search_source", events)
        self.assertEqual(events[-1], "done")

    def test_planner_cannot_introduce_role_outside_strategy(self):
        result = _sanitize_agent_plan(
            {"hypotheses": [
                {"source": "remotive", "role": "Project Manager", "query": "Project Manager"},
                {"source": "remotive", "role": "Software Engineer", "query": "Software Engineer"},
            ]},
            {"profile": {"roles": ["Project Manager"]}},
            {"target_roles": ["Project Manager"], "adjacent_roles": [], "broader_roles": []},
            ["remotive"], 8,
        )
        self.assertEqual([item["role"] for item in result], ["Project Manager"])

    def test_role_priority_uses_full_verified_work_evidence(self):
        candidate = {"profile": {
            "roles": ["Project / Operations Coordinator"],
            "industries": ["Crypto"],
            "work_experience": [{"title": "Operations Coordinator", "responsibilities": [
                "Managed procurement, suppliers, logistics and order processing",
                "Built workflow automation and coordinated projects",
            ]}],
        }}
        result = _role_evidence_priority(candidate, {"target_roles": ["Project Manager"]})
        labels = [item["role_family"] for item in result]
        self.assertIn("Project Manager", labels)
        self.assertIn("Operations Coordinator", labels)
        self.assertNotIn("Crypto", labels)

    def test_web_query_gets_job_intent(self):
        result = _sanitize_agent_plan(
            {"hypotheses": [{"source": "web_search", "role": "Project Manager", "query": "remote Vietnam"}]},
            {"profile": {"roles": ["Project Manager"]}},
            {"target_roles": ["Project Manager"], "remote_only": True},
            ["web_search"], 8,
        )
        self.assertIn("jobs", result[0]["query"])

    def test_unsupported_builtin_is_not_active(self):
        self.assertEqual(builtin_source_status(source_registry.builtin("djinni").adapter), "NEEDS_ADAPTER")
        self.assertEqual(builtin_source_status(source_registry.builtin("getmatch").adapter), "NEEDS_ADAPTER")

    def test_fallback_plan_uses_verified_role_evidence_and_constraints(self):
        plan = _fallback_agent_plan({
            "target_roles": ["Project Manager"],
            "adjacent_roles": [],
            "broader_roles": [],
            "role_evidence_priority": [{"role_family": "Operations Coordinator", "evidence_weight": 3}],
            "remote_only": True,
            "allowed_locations": ["Vietnam"],
            "languages": ["English B1"],
            "salary_constraints": "800 USD fixed",
        }, ["remotive"], 3)
        self.assertEqual([item["role"] for item in plan], ["Project Manager", "Operations Coordinator"])
        self.assertIn("Vietnam", plan[0]["query"])
        self.assertIs(plan[0]["filters"]["remote_only"], True)


if __name__ == "__main__":
    unittest.main()
