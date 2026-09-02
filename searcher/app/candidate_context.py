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
