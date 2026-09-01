import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost/test")
sys.path.insert(0, str(Path(__file__).parents[1]))

from app.web_tools import ToolRegistry, ToolRouter
from app.web_tools.careers_search import detect_ats, search_company_careers
from app.web_tools.interfaces import ToolResult
from app.web_tools.web_reader import JinaReaderBackend, validate_public_url
from app.web_tools.web_search import ConfiguredSearchBackend, ExaMcpBackend, _query_with_filters
from app.agent import AgentLimits, AgentSearchLoop


class ReadyBackend:
    name = "first"
    capabilities = frozenset({"web_search"})

    def health(self):
        return "ready", "ok"

    def execute(self, tool, **kwargs):
        return ToolResult(tool, "ERROR", error="temporary")


class FallbackBackend:
    name = "second"
    capabilities = frozenset({"web_search"})

    def health(self):
        return "ready", "ok"

    def execute(self, tool, **kwargs):
        return ToolResult(tool, "OK", [{"title": kwargs["query"], "url": "https://example.com/job"}])


class WebToolsTests(unittest.TestCase):
    def test_router_falls_back_after_backend_failure(self):
        router = ToolRouter(ToolRegistry([ReadyBackend(), FallbackBackend()]), retries=0)
        result = router.web_search("Project Coordinator", {"remote_only": True})
        self.assertEqual(result.status, "OK")
        self.assertEqual(result.metadata["backend"], "second")

    def test_router_keeps_candidate_queries_isolated(self):
        seen = []

        class CandidateBackend(FallbackBackend):
            def execute(self, tool, **kwargs):
                seen.append(kwargs["query"])
                return super().execute(tool, **kwargs)

        router = ToolRouter(ToolRegistry([CandidateBackend()]), retries=0)
        router.web_search("candidate-a Project Coordinator")
        router.web_search("candidate-b Compliance Coordinator")
        self.assertEqual(seen, ["candidate-a Project Coordinator", "candidate-b Compliance Coordinator"])

    def test_router_exposes_only_healthy_tool_capabilities(self):
        class UnhealthyBackend(FallbackBackend):
            name = "unhealthy"

            def health(self):
                return "unavailable", "offline"

        router = ToolRouter(ToolRegistry([UnhealthyBackend()]), retries=0)
        self.assertEqual(router.available_tools(), set())

    def test_private_ip_is_rejected(self):
        with self.assertRaises(ValueError):
            validate_public_url("http://127.0.0.1:8000/api")

    def test_internal_and_non_http_urls_are_rejected(self):
        for url in ("http://192.168.1.1/", "http://service.internal/", "ftp://example.com/job"):
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    validate_public_url(url)

    def test_ipv6_loopback_is_rejected(self):
        with self.assertRaises(ValueError):
            validate_public_url("http://[::1]/job")

    def test_jina_failure_isolated(self):
        with patch.object(JinaReaderBackend, "health", return_value=("ready", "ok")), \
             patch("app.web_tools.web_reader.httpx.Client", side_effect=RuntimeError("network")):
            result = JinaReaderBackend().execute("read_web_page", url="https://example.com/job")
        self.assertEqual(result.status, "ERROR")
        self.assertIn("RuntimeError", result.error)

    def test_ats_detection(self):
        self.assertEqual(detect_ats("https://boards.greenhouse.io/acme"), "greenhouse")
        self.assertEqual(detect_ats("https://jobs.lever.co/acme"), "lever")
        self.assertEqual(detect_ats("https://jobs.ashbyhq.com/acme"), "ashby")
        self.assertEqual(detect_ats("https://apply.workable.com/acme"), "workable")
        self.assertEqual(detect_ats("https://jobs.smartrecruiters.com/acme"), "smartrecruiters")

    def test_careers_discovery_uses_existing_adapter(self):
        discovery = ToolResult("discover_company", "OK", [{"url": "https://boards.greenhouse.io/acme"}])
        calls = []

        def discover(_query):
            return discovery

        def fetch(adapter, url):
            calls.append((adapter, url))
            return [{"external_id": "1", "title": "Project Coordinator", "source_url": url}]

        result = search_company_careers("Acme", discover, fetch)
        self.assertEqual(result.status, "OK")
        self.assertEqual(calls, [("greenhouse", "https://boards.greenhouse.io/acme")])
        self.assertEqual(result.items[0]["external_id"], "1")

    def test_no_fallback_endpoint_is_unavailable(self):
        with patch.dict(os.environ, {"WEB_SEARCH_FALLBACK_URL": ""}, clear=False):
            result = ConfiguredSearchBackend().execute("web_search", query="test")
        self.assertEqual(result.status, "UNAVAILABLE")

    def test_exa_mcp_payload_is_normalized(self):
        payload = {"content": [{"type": "text", "text": "Title: Remote Project Coordinator\nURL: https://example.com/job\nHighlights:\nRemote job in Vietnam"}]}
        completed = type("Completed", (), {"returncode": 0, "stdout": __import__("json").dumps(payload), "stderr": ""})()
        with patch.object(ExaMcpBackend, "health", return_value=("ready", "ok")), \
             patch("app.web_tools.web_search.subprocess.run", return_value=completed):
            result = ExaMcpBackend().execute("web_search", query="Project Coordinator jobs")
        self.assertEqual(result.status, "OK")
        self.assertEqual(result.items[0]["title"], "Remote Project Coordinator")
        self.assertEqual(result.items[0]["url"], "https://example.com/job")

    def test_exa_query_applies_explicit_filters(self):
        query = _query_with_filters("Project Coordinator jobs", {
            "remote_only": True, "geography": ["Vietnam"], "salary_min": 800, "language": ["English B1"],
        })
        self.assertIn("remote", query)
        self.assertIn("Vietnam", query)
        self.assertIn("800", query)
        self.assertIn("English B1", query)

    def test_agent_can_move_from_source_to_web_to_company_careers(self):
        plan = [
            {"source": "remotive", "query": "Project Coordinator", "role": "Project Coordinator"},
        ]
        next_steps = [
            {"source": "web_search", "query": "Project Coordinator remote", "role": "Project Coordinator"},
        ]
        final_step = [
            {"source": "search_company_careers", "query": "Acme careers", "role": "Project Coordinator"},
        ]
        seen = []

        def search(hypothesis):
            seen.append(hypothesis["source"])
            if hypothesis["source"] == "remotive":
                return {"jobs": [], "source_quality": "weak", "top_samples": [], "rejected_samples": []}
            if hypothesis["source"] == "web_search":
                return {"jobs": [], "source_quality": "weak", "top_samples": [], "rejected_samples": []}
            return {"jobs": [{"external_id": "strong"}], "source_quality": "good"}

        loop = AgentSearchLoop(
            limits=AgentLimits(max_steps=3, max_queries=3, max_inspected=1, max_ai_calls=1),
            initial_plan=lambda: plan,
            follow_up_plan=lambda previous, _feedback: next_steps if previous["source"] == "remotive" else final_step,
            search_source=search,
            inspect_vacancy=lambda job: job,
            evaluate_vacancy=lambda _: {"decision": "APPLY"},
            save_match=lambda *_: None,
            is_strong_match=lambda result: result["decision"] == "APPLY",
        )
        stats = loop.run()
        self.assertEqual(seen, ["remotive", "web_search", "search_company_careers"])
        self.assertEqual(stats["strong_match_count"], 1)


if __name__ == "__main__":
    unittest.main()
