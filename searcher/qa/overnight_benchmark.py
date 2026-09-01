"""Repeatable retrieval benchmark for the overnight ApplyOn QA cycle.

Run inside the searcher container with SEARCH_WEB_TOOLS_ENABLED=true and
SEARCH_EXA_ENABLED=true. It records compact metadata only; page contents and
credentials are never printed.
"""

from __future__ import annotations

import json
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from app.main import plan_agent_hypotheses
from app.strategy import build_search_strategy
from app.web_tools import ToolRegistry, ToolRouter
from app.web_tools.web_reader import JinaReaderBackend
from app.web_tools.web_search import ConfiguredSearchBackend, ExaMcpBackend


PROFILES = [
    ("A", ["Project Manager", "Operations Coordinator"], ["e-commerce", "logistics", "automation"], True),
    ("B", ["Customer Support Specialist", "Customer Success Coordinator"], ["client service", "CRM"], True),
    ("C", ["Junior Marketing Coordinator", "Content Coordinator"], ["content", "social media"], True),
    ("D", ["Finance Operations Coordinator", "Billing Specialist"], ["invoices", "reporting"], True),
    ("E", ["Recruiting Coordinator", "Talent Acquisition Coordinator"], ["interviews", "hiring"], True),
    ("F", ["Technical Project Manager", "Implementation Coordinator"], ["software delivery", "documentation"], True),
    ("G", ["Account Manager", "Sales Operations Coordinator"], ["B2B", "client relationships"], True),
    ("H", ["Project Coordinator", "Operations Assistant"], ["task tracking", "administration"], True),
]

JOB_QUERIES = [
    "remote project coordinator jobs Vietnam",
    "remote operations coordinator careers Vietnam",
    "remote e-commerce operations jobs worldwide",
    "remote logistics procurement coordinator vacancy",
    "remote workflow automation operations jobs n8n",
    "remote customer success coordinator jobs Vietnam",
    "remote customer support careers English",
    "remote junior marketing coordinator jobs",
    "remote content coordinator careers worldwide",
    "remote finance operations coordinator jobs",
    "remote billing operations specialist vacancy",
    "remote recruiting coordinator jobs",
    "remote talent acquisition coordinator careers",
    "remote technical project coordinator jobs",
    "remote implementation coordinator vacancy",
    "remote project delivery coordinator careers",
    "remote account manager B2B jobs Vietnam",
    "remote sales operations coordinator vacancy",
    "remote executive assistant operations jobs",
    "remote marketplace operations coordinator jobs",
    "remote supplier operations coordinator careers",
    "remote import logistics coordinator vacancy",
    "remote process improvement coordinator jobs",
    "remote workflow coordinator careers",
    "remote service operations coordinator vacancy",
    "remote onboarding coordinator jobs",
    "remote operations assistant careers Vietnam",
    "remote junior project manager jobs worldwide",
    "remote delivery coordinator vacancy English",
    "remote hiring operations coordinator jobs",
]


def _router() -> ToolRouter:
    return ToolRouter(ToolRegistry([ExaMcpBackend(), ConfiguredSearchBackend(), JinaReaderBackend()]), max_results=5, retries=1)


def _compact(result):
    return {
        "status": result.status,
        "count": len(result.items),
        "items": [{"title": item.get("title"), "url": item.get("url"), "domain": item.get("domain")} for item in result.items[:5]],
        "error": result.error,
        "latency_ms": result.metadata.get("latency_ms"),
    }


def main() -> None:
    profile_limit = int(os.getenv("BENCHMARK_PROFILE_LIMIT", str(len(PROFILES))))
    query_limit = int(os.getenv("BENCHMARK_QUERY_LIMIT", str(len(JOB_QUERIES))))
    router = _router()
    source_names = ["web_search", "discover_company", "search_company_careers"]
    matrix = []
    for key, roles, skills, remote in PROFILES[:profile_limit]:
        candidate = {"profile": {"roles": roles, "skills": skills, "industries": skills},
                     "preferences": {"remote_only": remote, "work_geography": "Vietnam/worldwide", "english_tolerance": "A2/B1", "minimum_income": "800 USD", "salary_type": "fixed"},
                     "verified_facts": []}
        strategy = build_search_strategy(candidate)
        started = time.monotonic()
        hypotheses = plan_agent_hypotheses(candidate, strategy, source_names)
        planner_ms = round((time.monotonic() - started) * 1000)
        results = []
        for hypothesis in hypotheses[:3]:
            if hypothesis.get("source") != "web_search":
                continue
            result = router.web_search(hypothesis["query"], hypothesis.get("filters") or {})
            results.append({"source": hypothesis.get("source"), "query": hypothesis.get("query"), "result": _compact(result)})
        matrix.append({"profile": key, "roles": roles, "strategy": strategy, "planner_ms": planner_ms, "hypotheses": hypotheses, "results": results})

    query_results = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = {pool.submit(router.web_search, query, {}): query for query in JOB_QUERIES[:query_limit]}
        for future in as_completed(futures):
            query_results.append({"query": futures[future], "result": _compact(future.result())})
    query_results.sort(key=lambda item: JOB_QUERIES.index(item["query"]))
    full = os.getenv("BENCHMARK_FULL") == "true"
    if full:
        payload = {"profiles": matrix, "job_query_results": query_results}
    else:
        payload = {
            "profiles": [
                {
                    "profile": row["profile"],
                    "roles": row["roles"],
                    "planner_ms": row["planner_ms"],
                    "hypotheses": [
                        {"source": h.get("source"), "query": h.get("query")}
                        for h in row["hypotheses"]
                    ],
                    "web_results": sum(r["result"]["count"] for r in row["results"]),
                }
                for row in matrix
            ],
            "job_query_summary": {
                "total_queries": len(query_results),
                "queries_with_results": sum(1 for row in query_results if row["result"]["count"]),
                "total_results": sum(row["result"]["count"] for row in query_results),
                "queries": [
                    {
                        "query": row["query"],
                        "status": row["result"]["status"],
                        "count": row["result"]["count"],
                        "latency_ms": row["result"]["latency_ms"],
                        "sample_urls": [item["url"] for item in row["result"]["items"][:2]],
                    }
                    for row in query_results
                ],
            },
        }
    print(json.dumps(payload, ensure_ascii=False))


if __name__ == "__main__":
    main()
