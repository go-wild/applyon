"""Candidate-specific search context and per-run search request handling."""

from __future__ import annotations

from copy import deepcopy
import re
from typing import Any

from app.strategy import normalize_remote_only, build_search_strategy


SEARCH_CONTEXT_VERSION = 1
_LIST_KEYS = {"geography", "locations", "languages", "excluded_roles", "roles"}
_OVERRIDE_KEYS = {"remote_only", "geography", "salary_min", "salary_type", "languages", "excluded_roles"}


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        values = value.replace(";", ",").split(",")
    elif isinstance(value, list):
        values = value
    else:
        values = []
    return list(dict.fromkeys(str(item).strip() for item in values if str(item).strip()))


def build_search_request(payload: Any = None) -> dict[str, Any]:
    """Normalize an optional per-run request without inventing candidate facts."""
    if not isinstance(payload, dict):
        return {"text": None, "overrides": {}}
    raw_overrides = payload.get("overrides") if isinstance(payload.get("overrides"), dict) else payload
    overrides: dict[str, Any] = {}
    for key in _OVERRIDE_KEYS:
        if key not in raw_overrides:
            continue
        value = raw_overrides[key]
        if key == "remote_only":
            value = normalize_remote_only(value)
        elif key in _LIST_KEYS:
            value = _strings(value)
        elif key == "salary_min":
            try:
                value = float(value)
            except (TypeError, ValueError):
                continue
        elif key == "salary_type":
            value = str(value or "").strip().lower()
            if value not in {"fixed", "variable"}:
                continue
        if value is not None and value != []:
            overrides[key] = value
    text = str(payload.get("text") or payload.get("query") or "").strip()[:500] or None
    return {"text": text, "overrides": overrides}


def apply_search_request(strategy: dict[str, Any], request: dict[str, Any]) -> dict[str, Any]:
    """Apply only explicit per-run narrowing; durable profile constraints win."""
    result = deepcopy(strategy)
    overrides = request.get("overrides") or {}
    requested_remote = overrides.get("remote_only")
    if result.get("remote_only") is True or requested_remote is True:
        result["remote_only"] = True
    elif requested_remote is False and result.get("remote_only") is None:
        result["remote_only"] = False

    requested_locations = _strings(overrides.get("geography"))
    if requested_locations:
        existing = _strings(result.get("allowed_locations"))
        result["allowed_locations"] = [item for item in requested_locations if not existing or item.lower() in {x.lower() for x in existing}]
        if not result["allowed_locations"]:
            result["allowed_locations"] = existing or requested_locations

    requested_salary = overrides.get("salary_min")
    if requested_salary is not None:
        existing_match = re.search(r"\d+(?:[.,]\d+)?", str(result.get("salary_constraints") or ""))
        existing_salary = float(existing_match.group(0).replace(",", ".")) if existing_match else None
        result["salary_constraints"] = max(existing_salary, requested_salary) if existing_salary is not None else requested_salary

    if overrides.get("salary_type"):
        result["salary_type"] = overrides["salary_type"]
    result["excluded_roles"] = list(dict.fromkeys([*(result.get("excluded_roles") or []), *(_strings(overrides.get("excluded_roles")))]))
    if overrides.get("languages"):
        result["languages"] = _strings(overrides["languages"])
    return result


def build_candidate_search_context(candidate: dict[str, Any], request: Any = None) -> dict[str, Any]:
    normalized_request = build_search_request(request)
    strategy = deepcopy(candidate.get("search_strategy") or build_search_strategy(candidate))
    effective_strategy = apply_search_request(strategy, normalized_request)
    updated_at = candidate.get("updated_at")
    profile_version = updated_at.isoformat() if hasattr(updated_at, "isoformat") else str(updated_at or "unknown")
    return {
        "version": SEARCH_CONTEXT_VERSION,
        "candidate_id": candidate.get("id"),
        "profile_version": profile_version,
        "verified_profile": deepcopy(candidate.get("profile") or {}),
        "verified_facts": deepcopy(candidate.get("verified_facts") or []),
        "preferences": deepcopy(candidate.get("preferences") or {}),
        "strategy": strategy,
        "effective_strategy": effective_strategy,
        "request": normalized_request,
    }


def compact_planner_context(context: dict[str, Any]) -> dict[str, Any]:
    """Keep planner input bounded while retaining evidence needed for role search."""
    profile = context.get("verified_profile") or {}
    experience = []
    for item in profile.get("work_experience") or []:
        if not isinstance(item, dict):
            continue
        experience.append({
            "title": item.get("title"),
            "responsibilities": [str(value)[:240] for value in (item.get("responsibilities") or [])[:5]],
        })
    return {
        "profile_version": context.get("profile_version"),
        "roles": [str(value) for value in (profile.get("roles") or [])[:12]],
        "skills": [str(value) for value in (profile.get("skills") or [])[:20]],
        "tools": [str(value) for value in (profile.get("tools") or [])[:12]],
        "industries": [str(value) for value in (profile.get("industries") or [])[:10]],
        "experience": experience[:8],
        "languages": context.get("strategy", {}).get("languages") or [],
        "strategy": context.get("effective_strategy") or {},
        "request": context.get("request") or {},
    }


def compact_planner_feedback(feedback: dict[str, Any] | None) -> dict[str, Any]:
    """Pass only bounded planner evidence; never copy normalized jobs into the prompt."""
    if not isinstance(feedback, dict):
        return {}
    compact: dict[str, Any] = {}
    for key in ("source", "query", "filters", "total_found", "source_quality"):
        if key in feedback:
            compact[key] = feedback[key]
    for key in ("top_samples", "rejected_samples"):
        values = feedback.get(key) or []
        compact[key] = [
            {name: str(item.get(name) or "")[:240] for name in ("title", "company", "location", "salary_text", "source_url", "reason") if name in item}
            for item in values[:5] if isinstance(item, dict)
        ]
    compact["quality_reasons"] = [str(value)[:240] for value in (feedback.get("quality_reasons") or [])[:5]]
    return compact


def compact_analysis_context(candidate: dict[str, Any]) -> dict[str, Any]:
    """Bound the repeated candidate payload used by vacancy analysis calls."""
    context = candidate.get("search_context") or build_candidate_search_context(candidate)
    compact = compact_planner_context(context)
    preferences = candidate.get("preferences") or {}
    decision_keys = (
        "remote_only", "work_format", "work_geography", "allowed_locations", "locations",
        "minimum_income", "salary_constraints", "salary_type", "languages", "language",
        "seniority", "excluded_roles", "excluded_categories", "prohibited_roles",
    )
    compact["preferences"] = {key: preferences[key] for key in decision_keys if key in preferences}
    compact["verified_facts"] = [
        {key: item.get(key) for key in ("key", "value", "source", "confidence") if key in item}
        for item in (candidate.get("verified_facts") or [])[:40]
        if isinstance(item, dict)
    ]
    return compact


def compact_text(value: Any, limit: int = 9000) -> str:
    """Keep both requirements at the beginning and compensation/details at the end."""
    text = str(value or "")
    if len(text) <= limit:
        return text
    tail = min(1500, limit // 4)
    return f"{text[:limit - tail]}\n...[truncated]...\n{text[-tail:]}"
