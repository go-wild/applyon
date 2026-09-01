import re
from typing import Any


SEARCH_STRATEGY_KEYS = (
    "target_roles", "adjacent_roles", "excluded_roles", "industries", "preferred_domains",
    "remote_only", "allowed_locations", "seniority", "languages", "positive_keywords",
    "negative_keywords", "salary_constraints", "broader_roles",
)


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        result = []
        for item in value:
            if isinstance(item, dict):
                item = item.get("language") or item.get("name") or item.get("value") or item.get("title")
            item = str(item or "").strip()
            if item:
                result.append(item)
        return result
    if isinstance(value, dict):
        return [str(key).strip() for key, enabled in value.items() if enabled and str(key).strip()]
    return [item.strip() for item in re.split(r"[,;\n|]", str(value)) if item.strip()]


def _role_list(value: Any) -> list[str]:
    """Parse role lists without treating yes/no answers as role names."""
    affirmative = {"да", "yes", "true", "1", "no", "нет", "false", "0"}
    return [item for item in _as_list(value) if item.lower() not in affirmative]


def _locations(value: Any) -> list[str]:
    values = _as_list(value)
    unrestricted = {"любые страны", "any country", "anywhere", "global", "worldwide"}
    return [] if any(item.lower() in unrestricted for item in values) else values


def _first(source: dict, keys: tuple[str, ...], default: Any = None) -> Any:
    for key in keys:
        if key in source and source[key] not in (None, "", []):
            return source[key]
    return default


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "yes", "да", "remote", "remote only", "fully remote", "только удалённая", "только удаленная"}


def normalize_remote_only(value: Any) -> bool | None:
    """Normalize an explicit work format; unknown input stays unknown."""
    if isinstance(value, bool):
        return value
    text = str(value or "").strip().lower().replace("ё", "е")
    if not text:
        return None
    office_terms = ("гибрид", "hybrid", "офис", "office", "onsite", "on-site", "очно", "vor ort")
    remote_terms = ("удален", "удаленка", "дистанцион", "remote", "fully remote", "work from home", "wfh")
    if any(term in text for term in office_terms):
        return False
    if any(term in text for term in remote_terms):
        return True
    if text in {"1", "true", "yes", "да"}:
        return True
    if text in {"0", "false", "no", "нет"}:
        return False
    return None


def build_search_strategy(candidate: dict) -> dict:
    """Build only from explicit profile/preferences/facts; never infer candidate claims."""
    profile = candidate.get("profile") or {}
    preferences = candidate.get("preferences") or {}
    facts = candidate.get("verified_facts") or []
    explicit = {**profile, **preferences}

    languages = _first(explicit, ("languages", "required_languages", "language"), [])
    if not languages:
        languages = [item.get("value") for item in facts if str(item.get("key") or "").lower() in {"language", "languages"}]

    explicit_remote = _first(explicit, ("remote_only",), None)
    remote_only = normalize_remote_only(explicit_remote)
    if remote_only is None:
        remote_only = normalize_remote_only(_first(explicit, ("work_format", "work_mode", "remote"), None))

    strategy = {
        "target_roles": _role_list(_first(explicit, ("target_roles", "desired_roles", "roles"), [])),
        "adjacent_roles": _role_list(_first(explicit, ("adjacent_roles", "related_roles"), [])),
        "excluded_roles": _as_list(_first(explicit, ("excluded_roles", "prohibited_roles", "excluded_categories"), [])),
        "industries": _as_list(_first(explicit, ("industries", "preferred_industries"), [])),
        "preferred_domains": _as_list(_first(explicit, ("preferred_domains", "domains"), [])),
        "remote_only": remote_only,
        "allowed_locations": _locations(_first(explicit, ("allowed_locations", "locations", "geography", "work_geography", "countries"), [])),
        "seniority": str(_first(explicit, ("seniority", "level"), "") or "").strip(),
        "languages": _as_list(languages),
        "positive_keywords": _as_list(_first(explicit, ("positive_keywords", "keywords", "must_have_keywords"), [])),
        "negative_keywords": _as_list(_first(explicit, ("negative_keywords",), [])),
        "salary_constraints": _first(explicit, ("salary_constraints", "salary", "minimum_salary", "minimum_income"), None),
        "broader_roles": _role_list(_first(explicit, ("broader_roles", "transferable_roles"), [])),
    }
    return strategy


def _constraint_suffix(strategy: dict) -> str:
    parts = []
    if strategy.get("remote_only"):
        parts.append("remote")
    if strategy.get("allowed_locations"):
        parts.append("(" + " OR ".join(strategy["allowed_locations"][:3]) + ")")
    if strategy.get("languages"):
        parts.append("(" + " OR ".join(strategy["languages"][:2]) + ")")
    return " ".join(parts)


def build_search_queries(strategy: dict, max_queries: int = 8) -> list[dict]:
    return [query for _level, queries in build_search_query_levels(strategy, max_queries) for query in queries]


def build_search_query_levels(strategy: dict, max_queries: int = 8) -> list[tuple[str, list[dict]]]:
    queries: list[dict] = []
    suffix = _constraint_suffix(strategy)
    branches = (
        ("target", strategy.get("target_roles") or []),
        ("adjacent", strategy.get("adjacent_roles") or []),
        ("broader", strategy.get("broader_roles") or []),
    )
    levels: list[tuple[str, list[dict]]] = []
    remaining = max_queries
    for level, roles in branches:
        level_queries: list[dict] = []
        for role in roles:
            query = " ".join(part for part in (role, suffix) if part).strip()
            level_queries.append({"branch": level, "role": role, "query": query})
            if len(level_queries) >= remaining:
                break
        if level_queries:
            levels.append((level, level_queries))
            remaining -= len(level_queries)
        if remaining <= 0:
            break
    return levels


def query_matches_job(job: dict, query: dict) -> bool:
    role = str(query.get("role") or "").lower().strip()
    if not role:
        return True
    title = str(job.get("title") or "").lower()
    text = " ".join(str(job.get(key) or "") for key in ("title", "description", "location")).lower()
    tokens = [token for token in re.findall(r"[a-zа-яё0-9]+", role) if len(token) >= 3]
    if not tokens:
        return False
    # Role queries are matched as a phrase-like AND: "project manager" must
    # contain both concepts. Prefer the title; use full text only when title
    # is unavailable in a source payload.
    haystack = title or text
    haystack_tokens = set(re.findall(r"[a-zа-яё0-9]+", haystack))
    return all(token in haystack_tokens or any(
        candidate.startswith(token[:5]) or token.startswith(candidate[:5])
        for candidate in haystack_tokens
        if len(candidate) >= 5
    ) for token in tokens)


def hard_strategy_filter(strategy: dict, job: dict) -> tuple[bool, str | None]:
    text = " ".join(str(job.get(key) or "") for key in ("title", "description", "location")).lower()
    title = str(job.get("title") or "").lower()
    if strategy.get("remote_only") and re.search(r"\b(onsite|on-site|hybrid|office-based|vor ort|vorort)\b", text):
        return False, "ONSITE_CONFLICT"
    for excluded in strategy.get("excluded_roles") or []:
        if str(excluded).lower() in title:
            return False, "EXCLUDED_ROLE"
    for keyword in strategy.get("negative_keywords") or []:
        if str(keyword).lower() in text:
            return False, "NEGATIVE_KEYWORD"
    allowed = [str(item).lower() for item in strategy.get("allowed_locations") or []]
    location = str(job.get("location") or "").lower()
    if allowed and location and not any(item in location for item in allowed) and re.search(r"\b(only|based in|required residence|must reside|только|проживани)\b", text):
        return False, "GEO_RESTRICTION"
    salary_constraint = strategy.get("salary_constraints")
    if salary_constraint:
        constraint_text = str(salary_constraint).lower()
        minimum_values = re.findall(r"\d+(?:[.,]\d+)?", constraint_text)
        salary_values = re.findall(r"\d+(?:[.,]\d+)?", str(job.get("salary_text") or "").lower())
        currencies = set(re.findall(r"\b(?:usd|eur|gbp|руб|rub|\$|€|£)\b", constraint_text))
        job_currencies = set(re.findall(r"\b(?:usd|eur|gbp|руб|rub|\$|€|£)\b", str(job.get("salary_text") or "").lower()))
        if minimum_values and salary_values and (not currencies or not job_currencies or currencies.intersection(job_currencies)):
            minimum = float(minimum_values[0].replace(",", "."))
            maximum = max(float(value.replace(",", ".")) for value in salary_values)
            if maximum < minimum:
                return False, "SALARY_CONFLICT"
    return True, None
