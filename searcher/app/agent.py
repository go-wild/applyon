from __future__ import annotations

from dataclasses import dataclass
import time
from typing import Any, Callable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


@dataclass(frozen=True)
class AgentLimits:
    max_steps: int = 8
    max_queries: int = 8
    max_inspected: int = 40
    max_ai_calls: int = 40
    max_duration_seconds: float = 300.0
    max_followup_plans: int = 2
    max_candidates_per_query: int = 10


def hypothesis_key(hypothesis: dict[str, Any]) -> tuple[str, str]:
    return (
        str(hypothesis.get("source") or "").strip().lower(),
        str(hypothesis.get("query") or "").strip().lower(),
    )


def vacancy_key(job: dict[str, Any]) -> tuple[str, ...]:
    source = str(job.get("source") or job.get("_agent_source") or "").strip().lower()
    external_id = str(job.get("external_id") or "").strip().lower()
    if external_id:
        return ("external", source, external_id)
    source_url = str(job.get("source_url") or "").strip()
    if source_url:
        parts = urlsplit(source_url)
        query = [(key, value) for key, value in parse_qsl(parts.query) if not key.lower().startswith(("utm_", "ref", "source"))]
        canonical = urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), urlencode(query), ""))
        return ("url", canonical)
    values = tuple(str(job.get(key) or "").strip().lower() for key in ("company", "title", "location"))
    return ("text", *values)


class AgentSearchLoop:
    """Small, bounded orchestration layer around existing source and match tools."""

    def __init__(
        self,
        *,
        limits: AgentLimits,
        initial_plan: Callable[[], list[dict[str, Any]]],
        follow_up_plan: Callable[[dict[str, Any], dict[str, Any]], list[dict[str, Any]]],
        search_source: Callable[[dict[str, Any]], list[dict[str, Any]] | dict[str, Any]],
        inspect_vacancy: Callable[[dict[str, Any]], dict[str, Any] | None],
        evaluate_vacancy: Callable[[dict[str, Any]], dict[str, Any]],
        save_match: Callable[[dict[str, Any], dict[str, Any]], None],
        is_strong_match: Callable[[dict[str, Any]], bool],
        on_progress: Callable[[dict[str, Any]], None] | None = None,
    ):
        self.limits = limits
        self.initial_plan = initial_plan
        self.follow_up_plan = follow_up_plan
        self.search_source = search_source
        self.inspect_vacancy = inspect_vacancy
        self.evaluate_vacancy = evaluate_vacancy
        self.save_match = save_match
        self.is_strong_match = is_strong_match
        self.on_progress = on_progress

    def run(self) -> dict[str, Any]:
        stats: dict[str, Any] = {
            "source_checked_count": 0,
            "search_directions_count": 0,
            "inspected_count": 0,
            "strong_match_count": 0,
            "error_count": 0,
            "ai_calls": 0,
            "agent_steps": 0,
            "queries": 0,
            "errors": [],
            "current_step": "planner",
            "current_source": None,
            "current_query": None,
            "followup_plans": 0,
        }
        started_at = time.monotonic()
        self._emit(stats)
        pending = list(self.initial_plan())[: self.limits.max_queries]
        seen_hypotheses: set[tuple[str, str]] = set()
        seen_vacancies: set[tuple[str, ...]] = set()

        while pending and stats["agent_steps"] < self.limits.max_steps:
            if time.monotonic() - started_at >= self.limits.max_duration_seconds:
                self._record_error(stats, "Agent search exceeded max duration")
                stats["current_step"] = "timeout"
                self._emit(stats)
                break
            if stats["queries"] >= self.limits.max_queries:
                break
            hypothesis = pending.pop(0)
            key = hypothesis_key(hypothesis)
            if key in seen_hypotheses or not key[0] or not key[1]:
                continue
            seen_hypotheses.add(key)
            stats["agent_steps"] += 1
            stats["queries"] += 1
            stats["search_directions_count"] = len(seen_hypotheses)
            stats["current_step"] = "search_source"
            stats["current_source"] = hypothesis.get("source")
            stats["current_query"] = hypothesis.get("query")
            self._emit(stats)
            try:
                tool_result = self.search_source(hypothesis)
                jobs = list(tool_result.get("jobs") or []) if isinstance(tool_result, dict) else list(tool_result or [])
                stats["source_checked_count"] = max(stats["source_checked_count"], len({item[0] for item in seen_hypotheses}))
            except Exception as exc:
                self._record_error(stats, f"{key[0]}: {type(exc).__name__}: {exc}")
                self._emit(stats)
                continue

            inspected_this_step = 0
            strong_before = stats["strong_match_count"]
            # Search tools may return a large feed. Only the bounded, already
            # ranked head of each hypothesis is allowed into expensive AI analysis.
            for job in jobs[: self.limits.max_candidates_per_query]:
                if stats["inspected_count"] >= self.limits.max_inspected:
                    break
                job_key = vacancy_key(job)
                if job_key in seen_vacancies:
                    continue
                seen_vacancies.add(job_key)
                stats["current_step"] = "inspect_vacancy"
                self._emit(stats)
                inspected = self.inspect_vacancy(job)
                if inspected is None:
                    continue
                inspected_this_step += 1
                stats["inspected_count"] += 1
                if stats["ai_calls"] >= self.limits.max_ai_calls:
                    break
                try:
                    stats["current_step"] = "evaluate_vacancy"
                    self._emit(stats)
                    result = self.evaluate_vacancy(inspected)
                    stats["ai_calls"] += 1
                    self.save_match(inspected, result)
                    if self.is_strong_match(result):
                        stats["strong_match_count"] += 1
                    self._emit(stats)
                except Exception as exc:
                    stats["ai_calls"] += 1
                    self._record_error(stats, f"{job.get('source')}:{job.get('external_id')}: {type(exc).__name__}: {exc}")
                    self._emit(stats)

            poor_results = inspected_this_step == 0 or stats["strong_match_count"] == strong_before
            if poor_results and stats["agent_steps"] < self.limits.max_steps and stats["followup_plans"] < self.limits.max_followup_plans and time.monotonic() - started_at < self.limits.max_duration_seconds:
                try:
                    stats["followup_plans"] += 1
                    stats["current_step"] = "followup_planner"
                    self._emit(stats)
                    feedback = dict(tool_result) if isinstance(tool_result, dict) else {}
                    feedback.pop("jobs", None)
                    feedback.update({
                        "previous_hypothesis": hypothesis,
                        "inspected_count": inspected_this_step,
                        "strong_match_count": stats["strong_match_count"],
                        "reason": "poor_results",
                    })
                    pending.extend(self.follow_up_plan(hypothesis, feedback))
                    pending = pending[: self.limits.max_queries]
                except Exception as exc:
                    self._record_error(stats, f"agent planner: {type(exc).__name__}: {exc}")
            self._emit(stats)
        stats["current_step"] = "done" if not stats["errors"] or stats["current_step"] != "timeout" else stats["current_step"]
        self._emit(stats)
        return stats

    @staticmethod
    def _record_error(stats: dict[str, Any], message: str) -> None:
        stats["error_count"] += 1
        stats["errors"].append(message)

    def _emit(self, stats: dict[str, Any]) -> None:
        if self.on_progress:
            self.on_progress(stats)
