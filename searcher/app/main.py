import hashlib
import html
import json
import os
import re
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx
import psycopg
from bs4 import BeautifulSoup
from fastapi import BackgroundTasks, Body, FastAPI, HTTPException
from openai import APIConnectionError, APITimeoutError, OpenAI, RateLimitError
from app.agent import AgentLimits, AgentSearchLoop, vacancy_key
from app.candidate_context import build_candidate_search_context, build_search_request, compact_analysis_context, compact_planner_context, compact_planner_feedback, compact_text
from app.sources import BuiltinSource, FunctionAdapter, SourceAdapter, SourceBlockedError, SourceRegistry, UnsupportedBuiltinAdapter, UnsupportedStructureError, adapter_for_url, detect_custom_type
from app.strategy import build_search_query_levels, build_search_queries, build_search_strategy, hard_strategy_filter, query_matches_job
from app.web_tools import ToolRegistry, ToolRouter
from app.web_tools.web_reader import JinaReaderBackend
from app.web_tools.web_search import ConfiguredSearchBackend, ExaMcpBackend

DATABASE_URL = os.environ["DATABASE_URL"]
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "").strip()
OPENROUTER_MODEL = os.environ.get("OPENROUTER_MODEL", "openrouter/free").strip()
REQUEST_TIMEOUT = float(os.environ.get("SEARCH_HTTP_TIMEOUT", "25"))
MAX_JOBS_PER_SOURCE = int(os.environ.get("MAX_JOBS_PER_SOURCE", "100"))
MAX_DESCRIPTION_CHARS = int(os.environ.get("MAX_DESCRIPTION_CHARS", "12000"))
FEED_MATCH_THRESHOLD = int(os.environ.get("FEED_MATCH_THRESHOLD", "60"))
AI_TIMEOUT_SECONDS = float(os.environ.get("SEARCH_AI_TIMEOUT", "45"))
AI_MAX_RETRIES = max(0, int(os.environ.get("SEARCH_AI_MAX_RETRIES", "3")))
AI_RETRY_BASE_SECONDS = float(os.environ.get("SEARCH_AI_RETRY_BASE", "1"))
AI_RETRY_MAX_SECONDS = float(os.environ.get("SEARCH_AI_RETRY_MAX", "8"))
STALE_RUN_TIMEOUT_SECONDS = float(os.environ.get("SEARCH_RUN_STALE_TIMEOUT", "900"))
WATCHDOG_INTERVAL_SECONDS = float(os.environ.get("SEARCH_RUN_WATCHDOG_INTERVAL", "60"))
AI_CONCURRENCY = max(1, int(os.environ.get("SEARCH_AI_CONCURRENCY", "4")))
try:
    LLM_MODEL_PRICING = json.loads(os.environ.get("LLM_MODEL_PRICING", "{}"))
except json.JSONDecodeError:
    LLM_MODEL_PRICING = {}
SEARCH_MAX_QUERIES = max(1, int(os.environ.get("SEARCH_MAX_QUERIES", "8")))
SEARCH_MIN_RESULTS_PER_SOURCE = max(1, int(os.environ.get("SEARCH_MIN_RESULTS_PER_SOURCE", "5")))
AGENT_ENABLED = os.environ.get("SEARCH_AGENT_ENABLED", "true").strip().lower() in {"1", "true", "yes"}
AGENT_MAX_STEPS = max(1, int(os.environ.get("SEARCH_AGENT_MAX_STEPS", "8")))
AGENT_MAX_QUERIES = max(1, int(os.environ.get("SEARCH_AGENT_MAX_QUERIES", "8")))
AGENT_MAX_INSPECTED = max(1, int(os.environ.get("SEARCH_AGENT_MAX_INSPECTED", "40")))
AGENT_MAX_AI_CALLS = max(1, int(os.environ.get("SEARCH_AGENT_MAX_AI_CALLS", "40")))
AGENT_MAX_DURATION_SECONDS = max(1.0, float(os.environ.get("SEARCH_AGENT_MAX_DURATION", "300")))
AGENT_MAX_FOLLOWUP_PLANS = max(0, int(os.environ.get("SEARCH_AGENT_MAX_FOLLOWUPS", "2")))
AGENT_INITIAL_PLAN_MAX = max(1, min(6, int(os.environ.get("SEARCH_AGENT_INITIAL_PLAN_MAX", "6"))))
PLANNER_MAX_OUTPUT_TOKENS = max(256, int(os.environ.get("SEARCH_PLANNER_MAX_OUTPUT_TOKENS", "900")))
AGENT_MAX_CANDIDATES_PER_QUERY = max(1, int(os.environ.get("SEARCH_AGENT_CANDIDATES_PER_QUERY", "10")))
ANALYSIS_MAX_OUTPUT_TOKENS = max(256, int(os.environ.get("SEARCH_ANALYSIS_MAX_OUTPUT_TOKENS", "700")))
AGENT_SOURCE_LIMIT = max(1, int(os.environ.get("SEARCH_AGENT_SOURCE_LIMIT", "50")))
SEARCH_WEB_TOOLS_ENABLED = os.environ.get("SEARCH_WEB_TOOLS_ENABLED", "false").strip().lower() in {"1", "true", "yes"}
SEARCH_WEB_MAX_RESULTS = max(1, int(os.environ.get("SEARCH_WEB_MAX_RESULTS", "10")))
SEARCH_WEB_RETRIES = max(0, int(os.environ.get("SEARCH_WEB_RETRIES", "1")))
ACTIVE_BUILTIN_SOURCE_NAMES = ["remotive", "arbeitnow", "remoteok", "himalayas", "working_nomads", "we_work_remotely", "jobspresso"]

app = FastAPI(title="ApplyOn Search Engine", version="0.2.0")
_watchdog_started = False


def clean_html(value: str | None) -> str:
    if not value:
        return ""
    soup = BeautifulSoup(html.unescape(value), "html.parser")
    text = soup.get_text("\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def parse_datetime(value: Any):
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value, tz=timezone.utc)
        except Exception:
            return None
    raw = str(value).strip()
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except Exception:
        return None


def fingerprint(job: dict) -> str:
    base = "|".join([
        str(job.get("company") or "").lower().strip(),
        str(job.get("title") or "").lower().strip(),
        str(job.get("location") or "").lower().strip(),
        str(job.get("source_url") or "").lower().strip(),
    ])
    return hashlib.sha256(base.encode("utf-8", errors="ignore")).hexdigest()


def fetch_remotive(query: str | None = None) -> list[dict]:
    url = "https://remotive.com/api/remote-jobs"
    with httpx.Client(timeout=REQUEST_TIMEOUT, follow_redirects=True) as client:
        params = {"limit": MAX_JOBS_PER_SOURCE}
        if query:
            params["search"] = query
        r = client.get(url, params=params)
        r.raise_for_status()
        data = r.json()
    jobs = []
    for item in (data.get("jobs") or [])[:MAX_JOBS_PER_SOURCE]:
        jobs.append({
            "source": "remotive",
            "external_id": str(item.get("id") or item.get("url")),
            "source_url": item.get("url"),
            "title": item.get("title") or "Untitled",
            "company": item.get("company_name"),
            "location": item.get("candidate_required_location") or "Remote",
            "salary_text": item.get("salary"),
            "description": clean_html(item.get("description"))[:MAX_DESCRIPTION_CHARS],
            "published_at": parse_datetime(item.get("publication_date")),
            "raw_json": item,
        })
    return jobs


def fetch_arbeitnow() -> list[dict]:
    url = "https://www.arbeitnow.com/api/job-board-api"
    with httpx.Client(timeout=REQUEST_TIMEOUT, follow_redirects=True) as client:
        r = client.get(url)
        r.raise_for_status()
        data = r.json()
    jobs = []
    for item in (data.get("data") or [])[:MAX_JOBS_PER_SOURCE]:
        external_id = item.get("slug") or item.get("url") or f"{item.get('company_name')}:{item.get('title')}"
        jobs.append({
            "source": "arbeitnow",
            "external_id": str(external_id),
            "source_url": item.get("url"),
            "title": item.get("title") or "Untitled",
            "company": item.get("company_name"),
            "location": item.get("location"),
            "salary_text": None,
            "description": clean_html(item.get("description"))[:MAX_DESCRIPTION_CHARS],
            "published_at": parse_datetime(item.get("created_at")),
            "raw_json": item,
        })
    return jobs


def fetch_remoteok() -> list[dict]:
    with httpx.Client(timeout=REQUEST_TIMEOUT, follow_redirects=True) as client:
        response = client.get("https://remoteok.com/api", headers={"Accept": "application/json", "User-Agent": "ApplyOn/1.0"})
        response.raise_for_status()
        data = response.json()
    if not isinstance(data, list):
        raise UnsupportedStructureError("RemoteOK payload is invalid")
    jobs = []
    for item in data:
        if not isinstance(item, dict) or not item.get("id") or not item.get("position"):
            continue
        jobs.append({
            "source": "remoteok", "external_id": str(item["id"]),
            "source_url": item.get("url") or f"https://remoteok.com/remote-jobs/{item['id']}",
            "title": item["position"], "company": item.get("company"),
            "location": item.get("location") or "Remote", "salary_text": item.get("salary_min") and f"{item.get('salary_min')} - {item.get('salary_max') or ''}" or None,
            "description": clean_html(item.get("description"))[:MAX_DESCRIPTION_CHARS],
            "published_at": parse_datetime(item.get("date")), "raw_json": item,
        })
    return jobs[:MAX_JOBS_PER_SOURCE]


def fetch_himalayas(query: str | None = None) -> list[dict]:
    with httpx.Client(timeout=REQUEST_TIMEOUT, follow_redirects=True) as client:
        params = {"q": query} if query else None
        response = client.get("https://himalayas.app/jobs/api", params=params, headers={"Accept": "application/json", "User-Agent": "ApplyOn/1.0"})
        response.raise_for_status()
        data = response.json()
    items = data.get("jobs") if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise UnsupportedStructureError("Himalayas jobs payload is invalid")
    jobs = []
    for item in items[:MAX_JOBS_PER_SOURCE]:
        if not isinstance(item, dict) or not item.get("id") or not item.get("title"):
            continue
        jobs.append({
            "source": "himalayas", "external_id": str(item["id"]), "source_url": item.get("url") or item.get("applicationLink"),
            "title": item["title"], "company": item.get("companyName") or item.get("company"),
            "location": item.get("location") or item.get("locationRestrictions") or "Remote", "salary_text": item.get("salary"),
            "description": clean_html(item.get("description") or item.get("excerpt"))[:MAX_DESCRIPTION_CHARS],
            "published_at": parse_datetime(item.get("pubDate") or item.get("publishedAt") or item.get("createdAt")), "raw_json": item,
        })
    return jobs


def fetch_working_nomads() -> list[dict]:
    with httpx.Client(timeout=REQUEST_TIMEOUT, follow_redirects=True) as client:
        response = client.get("https://www.workingnomads.com/api/exposed_jobs/", headers={"Accept": "application/json", "User-Agent": "ApplyOn/1.0"})
        response.raise_for_status()
        data = response.json()
    if not isinstance(data, list):
        raise UnsupportedStructureError("Working Nomads jobs payload is invalid")
    jobs = []
    for item in data[:MAX_JOBS_PER_SOURCE]:
        if not isinstance(item, dict) or not item.get("id") or not item.get("title"):
            continue
        jobs.append({
            "source": "working_nomads", "external_id": str(item["id"]), "source_url": item.get("url"),
            "title": item["title"], "company": item.get("company_name") or item.get("company"),
            "location": item.get("location") or "Remote", "salary_text": item.get("salary"),
            "description": clean_html(item.get("description"))[:MAX_DESCRIPTION_CHARS],
            "published_at": parse_datetime(item.get("date") or item.get("pub_date") or item.get("created_at")), "raw_json": item,
        })
    return jobs


def fetch_rss(url: str, source: str) -> list[dict]:
    with httpx.Client(timeout=REQUEST_TIMEOUT, follow_redirects=True) as client:
        response = client.get(url, headers={"Accept": "application/rss+xml, application/xml", "User-Agent": "ApplyOn/1.0"})
        response.raise_for_status()
    try:
        root = ET.fromstring(response.content)
    except ET.ParseError as exc:
        raise UnsupportedStructureError(f"{source} RSS payload is invalid") from exc
    jobs = []
    for item in root.findall(".//item")[:MAX_JOBS_PER_SOURCE]:
        def value(name: str) -> str:
            node = item.find(name)
            return (node.text or "").strip() if node is not None and node.text else ""
        title, link = value("title"), value("link")
        if not title or not link:
            continue
        jobs.append({
            "source": source, "external_id": link, "source_url": link, "title": title,
            "company": value("author") or None, "location": "Remote", "salary_text": None,
            "description": clean_html(value("description"))[:MAX_DESCRIPTION_CHARS],
            "published_at": parse_datetime(value("pubDate")), "raw_json": {"title": title, "link": link, "description": value("description")},
        })
    return jobs


def fetch_wwr() -> list[dict]:
    return fetch_rss("https://weworkremotely.com/remote-jobs.rss", "we_work_remotely")


def fetch_jobspresso() -> list[dict]:
    return fetch_rss("https://jobspresso.co/remote-work/feed/", "jobspresso")


def fetch_remote_co() -> list[dict]:
    return fetch_rss("https://remote.co/remote-jobs/feed/", "remote_co")


def fetch_nodesk() -> list[dict]:
    return fetch_rss("https://nodesk.co/remote-jobs/feed/", "nodesk")


source_registry = SourceRegistry([
    BuiltinSource("remotive", FunctionAdapter("remotive", "builtin", fetch_remotive, supports_queries=True)),
    BuiltinSource("arbeitnow", FunctionAdapter("arbeitnow", "builtin", fetch_arbeitnow)),
    BuiltinSource("remoteok", FunctionAdapter("remoteok", "builtin", fetch_remoteok)),
    BuiltinSource("himalayas", FunctionAdapter("himalayas", "builtin", fetch_himalayas, supports_queries=True)),
    BuiltinSource("working_nomads", FunctionAdapter("working_nomads", "builtin", fetch_working_nomads)),
    BuiltinSource("we_work_remotely", FunctionAdapter("we_work_remotely", "builtin", fetch_wwr)),
    BuiltinSource("jobspresso", FunctionAdapter("jobspresso", "builtin", fetch_jobspresso)),
    BuiltinSource("remote_co", UnsupportedBuiltinAdapter("remote_co", "builtin")),
    BuiltinSource("nodesk", UnsupportedBuiltinAdapter("nodesk", "builtin")),
    BuiltinSource("djinni", UnsupportedBuiltinAdapter("djinni", "builtin")),
    BuiltinSource("getmatch", UnsupportedBuiltinAdapter("getmatch", "builtin")),
])


def selected_sources(candidate_id: int) -> list[dict]:
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT source_mode,enabled_builtin_sources FROM candidate_source_settings WHERE candidate_id=%s", (candidate_id,))
        settings = cur.fetchone()
        cur.execute("SELECT id,url,enabled,status,detected_type,last_error FROM custom_sources WHERE candidate_id=%s AND enabled=TRUE ORDER BY id", (candidate_id,))
        custom = cur.fetchall()
    mode = settings[0] if settings else "AUTO"
    enabled_builtin = settings[1] if settings else ACTIVE_BUILTIN_SOURCE_NAMES
    result = []
    if mode in {"AUTO", "MIXED"}:
        for name in enabled_builtin:
            source = source_registry.builtin(str(name))
            if source:
                status = builtin_source_status(source.adapter)
                result.append({"name": source.name, "adapter": source.adapter, "status": status})
    if mode in {"CUSTOM", "MIXED"}:
        for source_id, url, _enabled, status, detected_type, last_error in custom:
            result.append({"name": f"custom:{source_id}", "adapter": source_registry.custom(url), "status": status, "url": url, "detected_type": detected_type, "last_error": last_error, "source_id": source_id})
    return result


def builtin_source_status(adapter: SourceAdapter) -> str:
    return "NEEDS_ADAPTER" if isinstance(adapter, UnsupportedBuiltinAdapter) else "ACTIVE"


def get_candidate(candidate_id: int) -> dict:
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT id, profile_json, search_preferences, updated_at FROM candidate_profiles WHERE id=%s", (candidate_id,))
        row = cur.fetchone()
        if not row:
            raise HTTPException(404, "candidate not found")
        cur.execute("SELECT fact_key, fact_value, confidence FROM verified_facts WHERE candidate_id=%s ORDER BY id", (candidate_id,))
        facts = [{"key": k, "value": v, "confidence": float(c) if c is not None else None} for k, v, c in cur.fetchall()]
        cur.execute("SELECT strategy_json, profile_updated_at FROM candidate_search_strategies WHERE candidate_id=%s", (candidate_id,))
        strategy_row = cur.fetchone()
    candidate = {"id": row[0], "profile": row[1] or {}, "preferences": row[2] or {}, "verified_facts": facts, "updated_at": row[3]}
    current_strategy = build_search_strategy(candidate)
    stored_strategy = strategy_row[0] if strategy_row and strategy_row[0] else None
    strategy_is_current = bool(stored_strategy and (not row[3] or strategy_row[1] == row[3]))
    # Rebuild a cached strategy when normalization rules change its canonical
    # remote flag; this keeps the agent aligned with the current onboarding answer.
    if strategy_is_current and stored_strategy.get("remote_only") == current_strategy.get("remote_only"):
        candidate["search_strategy"] = stored_strategy
    else:
        candidate["search_strategy"] = current_strategy
        save_search_strategy(candidate_id, row[3], candidate["search_strategy"])
    return candidate


def save_search_strategy(candidate_id: int, profile_updated_at: Any, strategy: dict) -> None:
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute("""
            INSERT INTO candidate_search_strategies(candidate_id,strategy_json,profile_updated_at)
            VALUES(%s,%s::jsonb,%s)
            ON CONFLICT(candidate_id) DO UPDATE SET strategy_json=EXCLUDED.strategy_json,
                profile_updated_at=EXCLUDED.profile_updated_at, updated_at=NOW()
        """, (candidate_id, json.dumps(strategy, ensure_ascii=False), profile_updated_at))
        conn.commit()


def list_ready_candidates() -> list[int]:
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT id FROM candidate_profiles
            WHERE COALESCE(profile_json, '{}'::jsonb) <> '{}'::jsonb
              AND COALESCE(search_preferences, '{}'::jsonb) <> '{}'::jsonb
            ORDER BY id
        """)
        return [r[0] for r in cur.fetchall()]


def upsert_vacancy(job: dict) -> tuple[int, bool]:
    fp = fingerprint(job)
    raw_json = json.dumps(job.get("raw_json") or {}, ensure_ascii=False)
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT id FROM vacancies WHERE source=%s AND external_id=%s", (job["source"], job["external_id"]))
        existing = cur.fetchone()
        cur.execute("""
            INSERT INTO vacancies(source,external_id,source_url,title,company,location,salary_text,description,raw_json,fingerprint,published_at)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s)
            ON CONFLICT(source, external_id)
            DO UPDATE SET source_url=EXCLUDED.source_url,
                          title=EXCLUDED.title,
                          company=EXCLUDED.company,
                          location=EXCLUDED.location,
                          salary_text=EXCLUDED.salary_text,
                          description=EXCLUDED.description,
                          raw_json=EXCLUDED.raw_json,
                          fingerprint=EXCLUDED.fingerprint,
                          published_at=COALESCE(EXCLUDED.published_at, vacancies.published_at)
            RETURNING id
        """, (
            job["source"], job["external_id"], job.get("source_url"), job["title"], job.get("company"),
            job.get("location"), job.get("salary_text"), job.get("description") or "", raw_json, fp, job.get("published_at")
        ))
        vacancy_id = cur.fetchone()[0]
        conn.commit()
    return vacancy_id, existing is None


def existing_match(candidate_id: int, vacancy_id: int) -> bool:
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM vacancy_matches WHERE candidate_id=%s AND vacancy_id=%s", (candidate_id, vacancy_id))
        return cur.fetchone() is not None


def _ai_error_status_code(exc: Exception) -> int | None:
    status_code = getattr(exc, "status_code", None)
    if status_code is not None:
        try:
            return int(status_code)
        except (TypeError, ValueError):
            pass
    response = getattr(exc, "response", None)
    status_code = getattr(response, "status_code", None)
    try:
        return int(status_code) if status_code is not None else None
    except (TypeError, ValueError):
        return None


def is_retryable_ai_error(exc: Exception) -> bool:
    """Retry only transient provider/network failures, never malformed model output."""
    if isinstance(exc, (RateLimitError, APIConnectionError, APITimeoutError, TimeoutError, httpx.TimeoutException, httpx.NetworkError)):
        return True
    status_code = _ai_error_status_code(exc)
    return status_code == 429 or status_code is not None and 500 <= status_code <= 599


def _usage_value(usage: Any, *names: str) -> int | None:
    for name in names:
        value = getattr(usage, name, None) if usage is not None else None
        if value is None and isinstance(usage, dict):
            value = usage.get(name)
        if value is not None:
            try:
                return int(value)
            except (TypeError, ValueError):
                return None
    return None


def _usage_tokens(response: Any) -> tuple[int | None, int | None, int | None]:
    usage = getattr(response, "usage", None)
    prompt = _usage_value(usage, "prompt_tokens", "input_tokens")
    completion = _usage_value(usage, "completion_tokens", "output_tokens")
    total = _usage_value(usage, "total_tokens")
    if total is None and prompt is not None and completion is not None:
        total = prompt + completion
    return prompt, completion, total


def _model_price(model: str) -> tuple[float, float]:
    value = LLM_MODEL_PRICING.get(model) or LLM_MODEL_PRICING.get("default") or {}
    if not isinstance(value, dict):
        return 0.0, 0.0
    return float(value.get("input_per_1m", value.get("prompt_per_1m", 0)) or 0), float(value.get("output_per_1m", value.get("completion_per_1m", 0)) or 0)


def _usage_cost(model: str, prompt_tokens: int | None, completion_tokens: int | None) -> float:
    input_price, output_price = _model_price(model)
    return ((prompt_tokens or 0) / 1_000_000 * input_price) + ((completion_tokens or 0) / 1_000_000 * output_price)


def record_llm_usage(*, run_id: int | None, candidate_id: int | None, call_type: str, model: str,
                     response: Any = None, latency_ms: int, outcome: str, retry_number: int,
                     vacancy_id: int | None = None, source: str | None = None, query: str | None = None) -> None:
    if run_id is None or candidate_id is None:
        return
    prompt_tokens, completion_tokens, total_tokens = _usage_tokens(response)
    cost = _usage_cost(model, prompt_tokens, completion_tokens)
    try:
        with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO llm_usage_events
                    (run_id,candidate_id,call_type,model,prompt_tokens,completion_tokens,total_tokens,
                     latency_ms,outcome,retry_number,vacancy_id,source,query,estimated_cost_usd)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                """,
                (run_id, candidate_id, call_type, model, prompt_tokens, completion_tokens, total_tokens,
                 max(0, latency_ms), outcome, retry_number, vacancy_id, source, query, cost),
            )
            planner_increment = 1 if call_type == "planner" else 0
            followup_increment = 1 if call_type == "followup_planner" else 0
            vacancy_increment = 1 if call_type == "vacancy_analysis" else 0
            cur.execute(
                """
                UPDATE search_runs
                SET planner_calls=planner_calls+%s, followup_calls=followup_calls+%s,
                    vacancy_ai_calls=vacancy_ai_calls+%s, total_llm_calls=total_llm_calls+1,
                    input_tokens=input_tokens+COALESCE(%s,0), output_tokens=output_tokens+COALESCE(%s,0),
                    total_tokens=total_tokens+COALESCE(%s,0), estimated_cost_usd=estimated_cost_usd+%s
                WHERE id=%s
                """,
                (planner_increment, followup_increment, vacancy_increment, prompt_tokens,
                 completion_tokens, total_tokens, cost, run_id),
            )
            conn.commit()
    except Exception:
        # Telemetry must never change search behavior if storage is unavailable.
        return


def call_openrouter_with_retry(client: OpenAI, *, model: str, messages: list[dict[str, str]], temperature: float,
                               max_tokens: int | None = None,
                               telemetry: dict[str, Any] | None = None):
    attempts = AI_MAX_RETRIES + 1
    for attempt in range(attempts):
        started = time.perf_counter()
        try:
            request = {"model": model, "messages": messages, "temperature": temperature}
            if max_tokens is not None:
                request["max_tokens"] = max_tokens
            response = client.chat.completions.create(**request)
            if telemetry:
                record_llm_usage(**telemetry, model=model, response=response,
                                 latency_ms=round((time.perf_counter() - started) * 1000),
                                 outcome="success", retry_number=attempt)
            return response
        except Exception as exc:
            if telemetry:
                record_llm_usage(**telemetry, model=model, response=None,
                                 latency_ms=round((time.perf_counter() - started) * 1000),
                                 outcome="error", retry_number=attempt)
            if attempt >= attempts - 1 or not is_retryable_ai_error(exc):
                raise
            delay = min(AI_RETRY_MAX_SECONDS, AI_RETRY_BASE_SECONDS * (2 ** attempt))
            time.sleep(max(0.0, delay))


def parse_ai_response(response: Any) -> dict:
    raw = ""
    choices = getattr(response, "choices", None) or []
    if choices:
        message = getattr(choices[0], "message", None)
        raw = str(getattr(message, "content", None) or "").strip()
    if not raw:
        raise RuntimeError("Model returned an empty response")

    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)

    try:
        result = json.loads(raw)
    except json.JSONDecodeError:
        start_json, end_json = raw.find("{"), raw.rfind("}")
        if start_json < 0 or end_json <= start_json:
            raise RuntimeError(f"Model returned non-JSON: {raw[:500]}")
        try:
            result = json.loads(raw[start_json:end_json + 1])
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"Model returned malformed JSON: {exc}") from exc
    if not isinstance(result, dict):
        raise RuntimeError("Model returned a JSON value instead of an object")
    return result


def _agent_query_tokens(value: str) -> set[str]:
    return {token for token in re.findall(r"[a-zа-яё0-9]+", value.lower()) if len(token) >= 3}


def _verified_search_vocabulary(candidate: dict, strategy: dict) -> set[str]:
    profile = candidate.get("profile") or {}
    values = [
        *(profile.get("roles") or []), *(profile.get("skills") or []),
        *(profile.get("industries") or []), *(profile.get("tools") or []),
        *(item.get("title") or "" for item in profile.get("work_experience") or [] if isinstance(item, dict)),
        *(responsibility for item in profile.get("work_experience") or [] if isinstance(item, dict) for responsibility in item.get("responsibilities") or []),
        *(strategy.get(key) or [] for key in ("target_roles", "adjacent_roles", "broader_roles", "positive_keywords")),
    ]
    return _agent_query_tokens(" ".join(str(value) for value in values))


def _role_evidence_priority(candidate: dict, strategy: dict) -> list[dict[str, Any]]:
    """Summarize role evidence; industry labels alone never define the role."""
    profile = candidate.get("profile") or {}
    scores: dict[str, int] = {}

    def add(role: object, score: int) -> None:
        key = str(role or "").strip()
        if key:
            scores[key] = scores.get(key, 0) + score

    for role in strategy.get("target_roles") or []:
        add(role, 10)
    for role in profile.get("roles") or []:
        add(role, 6)
    experience = [item for item in profile.get("work_experience") or [] if isinstance(item, dict)]
    for item in experience:
        add(item.get("title"), 5)

    evidence = " ".join(str(value or "") for value in [
        *(profile.get("skills") or []),
        *(profile.get("tools") or []),
        *(item.get("title") or "" for item in experience),
        *(responsibility for item in experience for responsibility in item.get("responsibilities") or []),
    ]).lower()
    families = {
        "Project / Delivery Coordination": ("project", "coordinate", "timeline", "deliverable", "stakeholder"),
        "Operations Coordination": ("operation", "procurement", "supplier", "logistics", "order", "dispatch", "vendor"),
        "Workflow / Process Operations": ("workflow", "process", "automation", "api", "webhook", "task", "improvement"),
        "E-commerce / Marketplace Operations": ("e-commerce", "marketplace", "ozon", "fulfillment", "product listing"),
        "Client / Service Operations": ("service", "customer", "client", "support", "contractor"),
    }
    for family, markers in families.items():
        weight = sum(evidence.count(marker) for marker in markers)
        if weight:
            add(family, min(8, weight))
    return [{"role_family": role, "evidence_weight": weight}
            for role, weight in sorted(scores.items(), key=lambda item: (-item[1], item[0]))[:12]]


def _fallback_agent_plan(strategy: dict, source_names: list[str], limit: int) -> list[dict]:
    """Safe plan used when the planner is unavailable or returns invalid JSON."""
    roles = []
    for level in ("target_roles", "adjacent_roles", "broader_roles"):
        roles.extend((level, role) for role in strategy.get(level) or [])
    # Add role families only when they are already grounded in verified evidence.
    # This keeps the fallback personalized without inventing candidate experience.
    for item in strategy.get("role_evidence_priority") or []:
        role = str(item.get("role_family") or "").strip() if isinstance(item, dict) else ""
        if role and not any(str(existing).lower() == role.lower() for _, existing in roles):
            roles.append(("evidence", role))
    result = []
    if not source_names:
        return result
    for index, (level, role) in enumerate(roles[:limit]):
        result.append({
            "source": source_names[index % len(source_names)],
            "role": role,
            "branch": level,
            "query": " ".join(part for part in (role, _constraint_suffix_for_agent(strategy)) if part).strip(),
            "filters": {"remote_only": strategy.get("remote_only"), "locations": strategy.get("allowed_locations") or [], "languages": strategy.get("languages") or [],
                        "salary_min": strategy.get("salary_constraints")},
        })
    return result


def _constraint_suffix_for_agent(strategy: dict) -> str:
    parts = []
    if strategy.get("remote_only"):
        parts.append("remote")
    parts.extend(str(item) for item in (strategy.get("allowed_locations") or [])[:2])
    parts.extend(str(item) for item in (strategy.get("languages") or [])[:2])
    salary = str(strategy.get("salary_constraints") or "").strip()
    if salary:
        parts.append(salary)
    parts.extend(str(item) for item in (strategy.get("positive_keywords") or [])[:3])
    return " ".join(parts)


AGENT_VIRTUAL_SOURCES = ["company_careers", "telegram"]
AGENT_WEB_SOURCES = ["web_search", "discover_company", "search_company_careers", "read_web_page"]


def _sanitize_agent_plan(raw: dict, candidate: dict, strategy: dict, source_names: list[str], limit: int) -> list[dict]:
    allowed_sources = {name.lower(): name for name in source_names}
    vocabulary = _verified_search_vocabulary(candidate, strategy)
    explicit_locations = {str(item).lower() for item in strategy.get("allowed_locations") or []}
    explicit_languages = {str(item).lower() for item in strategy.get("languages") or []}
    result = []
    for item in raw.get("hypotheses") or []:
        if not isinstance(item, dict):
            continue
        source = allowed_sources.get(str(item.get("source") or "").strip().lower())
        query = str(item.get("query") or "").strip()
        role = str(item.get("role") or "").strip()
        if not source or not query or (not role and source != "read_web_page"):
            continue
        if source == "read_web_page" and not role:
            role = "web page"
        if source in {"web_search", "discover_company", "search_company_careers"}:
            intent_terms = ("job", "jobs", "career", "careers", "hiring", "vacancy", "vacancies", "position", "role")
            if not any(term in query.lower() for term in intent_terms):
                query = f"{query} jobs careers".strip()
        role_tokens = _agent_query_tokens(role)
        if source not in AGENT_WEB_SOURCES and vocabulary and not role_tokens.intersection(vocabulary):
            continue
        if source not in AGENT_WEB_SOURCES and role_tokens and not _agent_query_tokens(query).intersection(role_tokens):
            continue
        supplied = item.get("filters") if isinstance(item.get("filters"), dict) else {}
        filters = {
            "remote_only": strategy.get("remote_only") if strategy.get("remote_only") is not None else None,
            "geography": [item for item in supplied.get("geography", supplied.get("locations", [])) if str(item).lower() in explicit_locations],
            "salary_min": supplied.get("salary_min") if supplied.get("salary_min") is not None else _salary_min(strategy.get("salary_constraints")),
            "salary_type": supplied.get("salary_type") or _salary_type(strategy.get("salary_constraints")),
            "language": [item for item in supplied.get("language", supplied.get("languages", [])) if str(item).lower() in explicit_languages],
            "seniority": strategy.get("seniority") or None,
            "excluded_roles": strategy.get("excluded_roles") or [],
        }
        result.append({"source": source, "role": role, "branch": str(item.get("branch") or "target"), "query": query, "filters": filters})
        if len(result) >= limit:
            break
    return result


def _salary_min(value: Any) -> float | None:
    if value is None:
        return None
    match = re.search(r"\d+(?:[.,]\d+)?", str(value))
    return float(match.group(0).replace(",", ".")) if match else None


def _salary_type(value: Any) -> str | None:
    text = str(value or "").lower()
    if any(term in text for term in ("fixed", "фикс", "оклад")):
        return "fixed"
    if any(term in text for term in ("variable", "commission", "комисс", "процент")):
        return "variable"
    return None


def plan_agent_hypotheses(candidate: dict, strategy: dict, source_names: list[str], feedback: dict | None = None,
                          *, run_id: int | None = None, candidate_id: int | None = None) -> list[dict]:
    plan_limit = AGENT_MAX_QUERIES if feedback else min(AGENT_INITIAL_PLAN_MAX, AGENT_MAX_QUERIES)
    fallback_strategy = {**strategy, "role_evidence_priority": _role_evidence_priority(candidate, strategy)}
    fallback = _fallback_agent_plan(fallback_strategy, source_names, plan_limit)
    if not OPENROUTER_API_KEY or not source_names:
        return fallback
    context = candidate.get("search_context") or build_candidate_search_context(candidate)
    planner_context = compact_planner_context({**context, "effective_strategy": strategy})
    planner_feedback = compact_planner_feedback(feedback)
    prompt = f"""
You are the search planner for a job-search agent. Build a small ordered list of search hypotheses.
Use ONLY the explicit candidate profile, preferences, verified facts, and the provided Search Strategy.
Never invent a skill, job history, location, language, salary or authorization.
Choose among the provided sources. Prefer precise role searches, then adjacent/transferable roles grounded in verified responsibilities, skills and industries.
The previous result is evidence, not just a count. If it is weak, change at least two of source, role, query formulation and filters; do not repeat the previous hypothesis.
Use company_careers when job boards are weak. Telegram is BLOCKED and must not be retried as if it were available.
For web_search, discover_company and search_company_careers, every query must have clear job intent (jobs, careers, hiring, vacancy or position). Never search people or profiles. Add remote, geography or salary constraints when useful, but do not make one industry/domain the candidate's identity: rank role families by the amount of verified responsibilities, skills and experience. Industries are secondary context unless explicitly stated as the target. Prefer several distinct role families before repeating one domain.
Filters must be explicit and truthful. Unknown vacancy data must remain eligible; reject only explicit conflicts.
Return JSON only: {{\"hypotheses\":[{{\"source\":\"...\",\"role\":\"...\",\"branch\":\"target|adjacent|broader\",\"query\":\"...\",\"filters\":{{}}}}]}}.
Maximum hypotheses: {plan_limit}.

SOURCES: {json.dumps(source_names, ensure_ascii=False)}
COMPACT VERIFIED CANDIDATE CONTEXT: {json.dumps(planner_context, ensure_ascii=False)}
ROLE EVIDENCE PRIORITY: {json.dumps(_role_evidence_priority(candidate, strategy), ensure_ascii=False)}
PREVIOUS RESULT: {json.dumps(planner_feedback, ensure_ascii=False)}
"""
    try:
        client = OpenAI(api_key=OPENROUTER_API_KEY, base_url="https://openrouter.ai/api/v1", timeout=AI_TIMEOUT_SECONDS, max_retries=0)
        response = call_openrouter_with_retry(
            client, model=OPENROUTER_MODEL, messages=[{"role": "user", "content": prompt}], temperature=0.0,
            max_tokens=PLANNER_MAX_OUTPUT_TOKENS,
            telemetry={"run_id": run_id, "candidate_id": candidate_id, "call_type": "followup_planner" if feedback else "planner",
                       "vacancy_id": None, "source": None, "query": None},
        )
        plan = _sanitize_agent_plan(parse_ai_response(response), candidate, strategy, source_names, plan_limit)
        if feedback:
            previous = feedback.get("previous_hypothesis") or {}
            previous_key = (str(previous.get("source") or "").lower(), str(previous.get("query") or "").lower())
            plan = [item for item in plan if (item["source"].lower(), item["query"].lower()) != previous_key]
            if not plan:
                fallback = _fallback_agent_plan(fallback_strategy, source_names, plan_limit)
                plan = [item for item in fallback if (item["source"].lower(), item["query"].lower()) != previous_key]
        return plan or fallback
    except Exception:
        return fallback


def analyze_match(candidate: dict, job: dict, *, run_id: int | None = None, candidate_id: int | None = None) -> dict:
    if not OPENROUTER_API_KEY:
        raise RuntimeError("OPENROUTER_API_KEY is missing")

    client = OpenAI(
        api_key=OPENROUTER_API_KEY,
        base_url="https://openrouter.ai/api/v1",
        timeout=AI_TIMEOUT_SECONDS,
        max_retries=0,
    )

    analysis_context = compact_analysis_context(candidate)
    prompt = f"""
You are the strict decision engine of an autonomous job-application agent.

Your priority is PRECISION, not application volume.
A false APPLY is much worse than a false SKIP.

Use ONLY facts explicitly contained in:
1. candidate profile,
2. search preferences,
3. verified facts,
4. vacancy text.

Never invent, assume, infer, or upgrade candidate facts.

Return ONLY valid JSON.

OUTPUT SCHEMA:

{{
  "decision": "APPLY" | "SKIP" | "NEED_INFO",
  "match_score": integer 0-100,

  "must_have_requirements": [string],
  "matched_must_haves": [string],
  "hard_failures": [string],
  "unknown_hard_requirements": [string],

  "reasons": [string],
  "missing_requirements": [string],
  "blocking_questions": [string],
  "summary": string
}}

STRICT DECISION LOGIC:

STEP 1 ? IDENTIFY HARD REQUIREMENTS

Separate vacancy requirements into:
- MUST HAVE
- NICE TO HAVE

Examples of MUST HAVE:
- required residence/country
- work authorization
- mandatory language level
- mandatory degree/license/certification
- current student status
- mandatory years/type of professional experience
- mandatory industry experience when explicitly required
- required onsite/hybrid presence
- required technical/product/developer experience
- required legal eligibility

STEP 2 ? HARD FAILURES

A HARD FAILURE exists when the vacancy explicitly requires something
and candidate data explicitly shows the candidate does not meet it.

Examples:
- Vacancy requires English C1; candidate has A2-B1.
- Vacancy requires residence in USA for 3 years; candidate profile does not meet this.
- Vacancy requires current university enrollment; candidate is not documented as a current student.
- Vacancy requires German B1 and candidate has no verified German.
- Vacancy is onsite/hybrid but preferences require remote-only.
- Vacancy requires professional software development experience and candidate does not have it.

Known hard failure => SKIP.

Transferable skills NEVER compensate for a hard failure.

STEP 3 ? UNKNOWN HARD REQUIREMENTS

Use NEED_INFO ONLY when:
- the requirement is genuinely mandatory;
- the candidate profile does not contain enough information to determine it;
- there is no existing evidence showing failure;
- one short user answer could realistically change the decision.

Do NOT use NEED_INFO when the available facts already show that the candidate fails.

STEP 4 ? TRANSFERABLE EXPERIENCE

Transferable experience can improve match_score for responsibilities
and nice-to-have requirements.

It CANNOT replace mandatory:
- product-management experience,
- software-development experience,
- language level,
- work authorization,
- residency,
- education,
- certification,
- industry experience explicitly marked mandatory.

STEP 5 ? APPLY

APPLY is allowed ONLY when ALL of the following are true:
- no hard_failures;
- no unknown_hard_requirements that block a truthful application;
- all material MUST HAVE requirements are satisfied;
- candidate can truthfully perform the role;
- search preferences are satisfied;
- match_score >= 80.

A different job title alone is NOT a reason to reject the role.
Compare actual responsibilities.

STEP 6 ? SKIP

SKIP when:
- any hard requirement fails;
- role conflicts with search preferences;
- role is materially outside candidate experience;
- candidate would need invented or exaggerated experience;
- match_score < 70.

For score 70-79:
- APPLY is forbidden.
- use SKIP unless a genuinely unknown hard fact justifies NEED_INFO.

SPECIAL RULES:

- Internship / Working Student / Praktikant / Trainee roles:
  If the vacancy requires current student status and it is not verified,
  do NOT assume it.
  If available candidate data indicates the person is not a current student,
  SKIP.

- Language:
  Never say a language level "should be sufficient".
  Compare stated candidate level directly against stated vacancy requirement.

- Location:
  Never assume residency, citizenship, visa or work authorization.

- Age:
  Never infer or assume age from work history.

- Industry:
  Adult, gambling, finance, crypto, healthcare etc. must be assessed against
  the user's stated exclusions/preferences and actual candidate experience.
  Never assume willingness.

FORBIDDEN REASONING PHRASES:
- "assumed"
- "probably"
- "likely has"
- "should be sufficient"
- "appears to have"
- "can be inferred"

CANDIDATE PROFILE:
{json.dumps(analysis_context, ensure_ascii=False)}

VACANCY:
Title: {job.get('title')}
Company: {job.get('company')}
Location: {job.get('location')}
Salary: {job.get('salary_text')}
Source: {job.get('source')}

Description:
{compact_text(job.get('description'), min(MAX_DESCRIPTION_CHARS, 9000))}
"""

    response = call_openrouter_with_retry(
        client,
        model=OPENROUTER_MODEL,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.0,
        max_tokens=ANALYSIS_MAX_OUTPUT_TOKENS,
        telemetry={"run_id": run_id, "candidate_id": candidate_id, "call_type": "vacancy_analysis",
                   "vacancy_id": job.get("_vacancy_id"), "source": job.get("source"), "query": job.get("_agent_query")},
    )
    result = parse_ai_response(response)

    try:
        score = max(0, min(100, int(result.get("match_score") or 0)))
    except Exception:
        score = 0

    hard_failures = [
        str(x).strip()
        for x in (result.get("hard_failures") or [])
        if str(x).strip()
    ]

    unknown_hard = [
        str(x).strip()
        for x in (result.get("unknown_hard_requirements") or [])
        if str(x).strip()
    ]

    questions = [
        str(x).strip()
        for x in (result.get("blocking_questions") or [])
        if str(x).strip()
    ]

    requested_decision = str(
        result.get("decision") or "SKIP"
    ).upper()

    # Deterministic safety layer.
    # AI recommendation cannot bypass these rules.

    if hard_failures:
        decision = "SKIP"

    elif unknown_hard:
        if questions:
            decision = "NEED_INFO"
        else:
            decision = "SKIP"

    elif score >= 80 and requested_decision == "APPLY":
        decision = "APPLY"

    elif 70 <= score < 80:
        decision = "NEED_INFO" if questions else "SKIP"

    else:
        decision = "SKIP"

    # APPLY must never survive below threshold.
    if decision == "APPLY" and score < 80:
        decision = "SKIP"

    result["decision"] = decision
    result["match_score"] = score
    result["hard_failures"] = hard_failures
    result["unknown_hard_requirements"] = unknown_hard
    result["blocking_questions"] = questions

    return result


def _preference_text(preferences: dict, keys: tuple[str, ...]) -> str:
    return " ".join(str(preferences.get(key) or "") for key in keys).lower()


def _job_text(job: dict) -> str:
    return " ".join(str(job.get(key) or "") for key in ("title", "company", "location", "description")).lower()


def _preference_allows(preferences: dict, keys: tuple[str, ...]) -> bool:
    value = _preference_text(preferences, keys)
    return any(token in value for token in ("allow", "allowed", "разреш", "да", "yes", "true"))


def _candidate_has_language(candidate: dict, language: str) -> bool:
    needle = language.lower()
    values = [str(item.get("key") or "") + " " + str(item.get("value") or "") for item in candidate.get("verified_facts", [])]
    values.extend(str(candidate.get("preferences", {}).get(key) or "") for key in ("languages", "required_language", "language"))
    return any(needle in value.lower() for value in values)


def prefilter_vacancy(candidate: dict, job: dict) -> dict:
    """Return a conservative deterministic decision before any OpenRouter call."""
    preferences = candidate.get("preferences") or {}
    text = _job_text(job)
    title = str(job.get("title") or "").lower()
    reasons: list[dict[str, str]] = []

    if not _preference_allows(preferences, ("internships", "allow_internships", "student_roles")) and re.search(r"\b(intern(ship)?|praktikum|werkstudent|working student|trainee)\b", text):
        reasons.append({"code": "INTERNSHIP", "text": "Internship or student role is not allowed by preferences"})

    remote_only = _preference_text(preferences, ("work_format", "work_mode", "remote"))
    if any(token in remote_only for token in ("только удал", "remote only", "fully remote", "100% remote")) and re.search(r"\b(onsite|on-site|hybrid|office-based|vor ort|vorort|büro)\b", text):
        reasons.append({"code": "ONSITE_CONFLICT", "text": "Explicit onsite or hybrid format conflicts with remote-only preference"})

    developer_title = re.search(r"\b(software|data|backend|frontend|full[- ]stack|devops|machine learning|ml)\s+(developer|engineer|entwickler|ingenieur)\b|\b(senior|staff|principal)\s+[^\n]{0,30}\b(developer|engineer|entwickler|ingenieur)\b", title)
    target_roles = _preference_text(preferences, ("target_roles", "roles", "desired_roles")) + " " + json.dumps(candidate.get("profile") or {}, ensure_ascii=False).lower()
    if developer_title and not re.search(r"\b(developer|software engineer|data engineer|backend|frontend|devops|programmer|разработчик)\b", target_roles):
        reasons.append({"code": "DEVELOPER_ROLE", "text": "Software/data developer role is outside target roles"})

    language_patterns = {
        "german": r"\b(german|deutsch|deutsche|немецк(?:ий|ого|ому))\b[^.\n]{0,80}\b(required|mandatory|fluent|c1|c2|b2|must)\b|\b(required|mandatory|fluent|c1|c2|b2|must)\b[^.\n]{0,80}\b(german|deutsch|немецк)",
        "french": r"\b(french|français|французск)\b[^.\n]{0,80}\b(required|mandatory|fluent|c1|c2|b2|must)\b|\b(required|mandatory|fluent|c1|c2|b2|must)\b[^.\n]{0,80}\b(french|français|французск)",
        "spanish": r"\b(spanish|español|испанск)\b[^.\n]{0,80}\b(required|mandatory|fluent|c1|c2|b2|must)\b|\b(required|mandatory|fluent|c1|c2|b2|must)\b[^.\n]{0,80}\b(spanish|español|испанск)",
    }
    for language, pattern in language_patterns.items():
        if re.search(pattern, text, re.IGNORECASE) and not _candidate_has_language(candidate, language):
            reasons.append({"code": "MANDATORY_LANGUAGE", "text": f"Explicit mandatory {language} requirement is not verified for candidate"})
            break

    if re.search(r"\b(must be|currently|enrolled|active)\b[^.\n]{0,40}\b(student|studying|university|college)\b|\b(student|university|college)\b[^.\n]{0,40}\b(required|mandatory|must)\b", text):
        reasons.append({"code": "STUDENT_REQUIRED", "text": "Vacancy explicitly requires student status"})

    excluded = _preference_text(preferences, ("excluded_roles", "excluded_categories", "prohibited_roles"))
    if re.search(r"(звонк|phone|call|телефон|cold call|telemarketing)", excluded) and re.search(r"\b(phone|call|cold call|telemarketing|telesales|telefon|inside sales)\b", text):
        reasons.append({"code": "PHONE_SALES", "text": "Explicit phone-sales work conflicts with excluded roles"})

    return {
        "decision": "PREFILTER_SKIP" if reasons else "PASS_TO_AI",
        "reason_codes": [item["code"] for item in reasons],
        "reasons": reasons,
    }


def save_match(candidate_id: int, vacancy_id: int, result: dict):
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        reasons = list(result.get("reasons") or [])
        if result.get("summary"):
            reasons.append(str(result["summary"]))
        missing = list(result.get("missing_requirements") or [])
        questions = list(result.get("blocking_questions") or [])
        if questions:
            missing.extend([f"QUESTION: {x}" for x in questions])
        cur.execute("""
            INSERT INTO vacancy_matches(candidate_id,vacancy_id,match_score,decision,reasons,missing_requirements,hard_failures)
            VALUES(%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s::jsonb)
            ON CONFLICT(candidate_id,vacancy_id)
            DO UPDATE SET match_score=EXCLUDED.match_score,
                          decision=EXCLUDED.decision,
                          reasons=EXCLUDED.reasons,
                          missing_requirements=EXCLUDED.missing_requirements,
                          hard_failures=EXCLUDED.hard_failures,
                          created_at=NOW()
        """, (
            candidate_id, vacancy_id, result["match_score"], result["decision"],
            json.dumps(reasons, ensure_ascii=False), json.dumps(missing, ensure_ascii=False),
            json.dumps(result.get("hard_failures") or [], ensure_ascii=False)
        ))
        conn.commit()


def feed_eligible(result: dict) -> bool:
    decision = str(result.get("decision") or "SKIP").upper()
    score = int(result.get("match_score") or 0)
    hard_failures = result.get("hard_failures") or []
    return not hard_failures and (decision in {"APPLY", "NEED_INFO"} or (decision == "SKIP" and score >= FEED_MATCH_THRESHOLD))


def canonical_url(value: object) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    parsed = urlsplit(raw)
    query = [(key, val) for key, val in parse_qsl(parsed.query, keep_blank_values=True) if key.lower() not in {"utm_source", "utm_medium", "utm_campaign", "ref", "source"}]
    return urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), parsed.path.rstrip("/"), urlencode(query), ""))


def vacancy_dedupe_keys(job: dict) -> set[str]:
    source = str(job.get("source") or "").lower().strip()
    external_id = str(job.get("external_id") or "").lower().strip()
    url = canonical_url(job.get("source_url"))
    company = re.sub(r"\s+", " ", str(job.get("company") or "").lower()).strip()
    title = re.sub(r"\s+", " ", str(job.get("title") or "").lower()).strip()
    location = re.sub(r"\s+", " ", str(job.get("location") or "").lower()).strip()
    keys = {f"job:{company}|{title}|{location}"}
    if external_id:
        keys.add(f"external:{source}|{external_id}")
    if url:
        keys.add(f"url:{url}")
    return keys


def dedupe_jobs(jobs: list[tuple[dict, str]]) -> list[tuple[dict, str]]:
    seen: set[str] = set()
    unique: list[tuple[dict, str]] = []
    for item in jobs:
        job, source_name = item[:2]
        keys = vacancy_dedupe_keys(job)
        if seen.intersection(keys):
            continue
        seen.update(keys)
        unique.append(item)
    return unique


def cheap_priority_score(candidate: dict, job: dict) -> int:
    """Deterministic ordering hint; it never changes AI or feed decisions."""
    preferences = candidate.get("preferences") or {}
    strategy = candidate.get("search_strategy") or {}
    target_text = " ".join(strategy.get("target_roles") or []) or _preference_text(preferences, ("target_roles", "roles", "desired_roles"))
    target_text += " " + " ".join(strategy.get("positive_keywords") or [])
    title = str(job.get("title") or "").lower()
    score = 40
    target_tokens = {token for token in re.findall(r"[a-zа-яё]{4,}", target_text) if token not in {"manager", "role", "roles"}}
    if target_tokens.intersection(re.findall(r"[a-zа-яё]{4,}", title)):
        score += 25
    full_text = _job_text(job)
    if any(token in full_text for token in ("remote", "remotely", "work from home", "distributed")):
        score += 10
    if job.get("salary_text"):
        score += 5
    published = parse_datetime(job.get("published_at"))
    if published:
        age_days = max(0, (datetime.now(timezone.utc) - (published if published.tzinfo else published.replace(tzinfo=timezone.utc))).days)
        score += max(0, 20 - min(20, age_days))
    return max(0, min(100, score))


def agent_role_relevance(job: dict, hypothesis: dict) -> bool:
    """Keep native source results broad enough for adjacent roles, then rank before AI."""
    role = str(hypothesis.get("role") or "").lower()
    tokens = [token for token in re.findall(r"[a-zа-яё0-9]+", role) if len(token) >= 3]
    if not tokens:
        return False
    title = str(job.get("title") or "").lower()
    text = _job_text(job).lower()
    if title:
        title_words = re.findall(r"[a-zа-яё0-9]+", title)
        matched = sum(1 for token in tokens if token in title_words or any(word.startswith(token[:5]) for word in title_words if len(word) >= 5))
    else:
        matched = sum(1 for token in tokens if token in text or any(word.startswith(token[:5]) for word in re.findall(r"[a-zа-яё0-9]+", text) if len(word) >= 5))
    return matched >= (len(tokens) if len(tokens) > 1 else 1)


def run_payload(row: tuple) -> dict:
    return {
        "run_id": row[0], "status": row[1], "fetched_count": row[2] or 0,
        "prefiltered_count": row[3] or 0, "analyzed_count": row[4] or 0,
        "apply_count": row[5] or 0, "skip_count": row[6] or 0,
        "need_info_count": row[7] or 0, "show_count": row[8] or 0,
        "error_count": row[9] or 0, "source_checked_count": row[10] or 0,
        "search_directions_count": row[11] or 0, "inspected_count": row[12] or 0,
        "strong_match_count": row[13] or 0, "source_metrics": row[14] or {},
        "started_at": row[15], "finished_at": row[16],
        "last_progress_at": row[17], "last_error": row[18],
        "planner_calls": row[19] or 0, "followup_calls": row[20] or 0,
        "vacancy_ai_calls": row[21] or 0, "total_llm_calls": row[22] or 0,
        "input_tokens": row[23] or 0, "output_tokens": row[24] or 0,
        "total_tokens": row[25] or 0, "estimated_cost_usd": float(row[26] or 0),
        "current_step": row[27], "current_source": row[28], "current_query": row[29],
    }


def update_run_progress(run_id: int, stats: dict, status: str | None = None, error_text: str | None = None, finish: bool = False):
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute("""
            UPDATE search_runs
            SET status=COALESCE(%s, status), fetched_count=%s, new_vacancies_count=%s,
                prefiltered_count=%s, analyzed_count=%s, apply_count=%s, skip_count=%s,
                need_info_count=%s, show_count=%s, error_count=%s,
                source_checked_count=%s, search_directions_count=%s, inspected_count=%s,
                strong_match_count=%s, source_metrics=%s::jsonb,
                error_text=COALESCE(%s, error_text),
                last_error=COALESCE(%s, last_error),
                last_progress_at=NOW(),
                current_step=%s, current_source=%s, current_query=%s,
                finished_at=CASE WHEN %s THEN NOW() ELSE finished_at END
            WHERE id=%s AND status='running'
        """, (status, stats["fetched"], stats["new"], stats["prefiltered"], stats["analyzed"],
               stats["APPLY"], stats["SKIP"], stats["NEED_INFO"], stats["SHOW"], len(stats["errors"]),
              stats.get("source_checked_count", 0), stats.get("search_directions_count", 0),
              stats.get("inspected_count", 0), stats.get("strong_match_count", 0),
              json.dumps(stats["sources"], ensure_ascii=False), error_text, error_text,
              stats.get("current_step"), stats.get("current_source"), stats.get("current_query"), finish, run_id))
        conn.commit()


def mark_stale_runs() -> int:
    """Fail runs that stopped reporting progress, so they cannot remain running forever."""
    error = f"Search run stalled: no progress for {int(STALE_RUN_TIMEOUT_SECONDS)} seconds"
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute("""
            UPDATE search_runs
            SET status='failed', error_text=COALESCE(error_text, %s), last_error=%s, finished_at=NOW()
            WHERE status='running'
              AND last_progress_at < NOW() - (%s * INTERVAL '1 second')
        """, (error, error, STALE_RUN_TIMEOUT_SECONDS))
        count = cur.rowcount
        conn.commit()
    return count


def mark_interrupted_runs() -> int:
    """Close in-process jobs that could not survive a searcher restart."""
    error = "Search run interrupted because the searcher process restarted"
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute("""
            UPDATE search_runs
            SET status='failed', error_text=COALESCE(error_text, %s),
                last_error=%s, current_step='interrupted', finished_at=COALESCE(finished_at, NOW())
            WHERE status='running'
        """, (error, error))
        count = cur.rowcount
        conn.commit()
    return count


def _watchdog_loop() -> None:
    while True:
        try:
            mark_stale_runs()
        except Exception:
            # A temporary database outage must not kill the watchdog thread.
            pass
        time.sleep(max(1.0, WATCHDOG_INTERVAL_SECONDS))


@app.on_event("startup")
def start_stale_run_watchdog() -> None:
    global _watchdog_started
    if _watchdog_started:
        return
    _watchdog_started = True
    try:
        mark_interrupted_runs()
    except Exception:
        # Startup must remain available even if the database is temporarily unavailable.
        pass
    threading.Thread(target=_watchdog_loop, name="search-run-watchdog", daemon=True).start()


def create_search_run(candidate_id: int, sources: list[str], search_request: dict | None = None) -> tuple[int, bool]:
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT id FROM search_runs WHERE candidate_id=%s AND status='running' ORDER BY id DESC LIMIT 1", (candidate_id,))
        active = cur.fetchone()
        if active:
            return active[0], False
        try:
            cur.execute("INSERT INTO search_runs(candidate_id,sources,search_request) VALUES(%s,%s::jsonb,%s::jsonb) RETURNING id", (candidate_id, json.dumps(sources), json.dumps(search_request or {}, ensure_ascii=False)))
            return cur.fetchone()[0], True
        except psycopg.errors.UniqueViolation:
            conn.rollback()
            cur.execute("SELECT id FROM search_runs WHERE candidate_id=%s AND status='running' ORDER BY id DESC LIMIT 1", (candidate_id,))
            active = cur.fetchone()
            if not active:
                raise
            return active[0], False


def update_custom_source_status(source_id: int, status: str, error: str | None = None):
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute("UPDATE custom_sources SET status=%s,last_error=%s,last_checked_at=NOW() WHERE id=%s", (status, error, source_id))


def _process_run_legacy(run_id: int, candidate_id: int, candidate: dict | None = None):
    stats = {"fetched": 0, "new": 0, "prefiltered": 0, "analyzed": 0, "APPLY": 0, "SKIP": 0,
             "NEED_INFO": 0, "SHOW": 0, "errors": [], "sources": {}}
    try:
        candidate = candidate or get_candidate(candidate_id)
        all_jobs = []
        strategy = candidate.get("search_strategy") or build_search_strategy(candidate)
        query_levels = build_search_query_levels(strategy, SEARCH_MAX_QUERIES) or [("broader", [{"branch": "broader", "role": "", "query": ""}])]
        pool_seen_keys: set[str] = set()
        for source in selected_sources(candidate_id):
            name = source["name"]
            stats["sources"][name] = {"status": source["status"], "url": source.get("url"), "detected_type": source.get("detected_type"), "raw_fetched": 0, "fetched": 0, "passed_prefilter": 0, "prefiltered": 0, "analyzed": 0, "show": 0, "errors": 0, "branches": {}}
            if not source.get("adapter"):
                continue
            source_cache = None
            source_seen_keys: set[str] = set()
            source_level_jobs: list[dict] = []
            for level, level_queries in query_levels:
              for query in level_queries:
                branch_id = f"{query['branch']}:{query['role'] or 'feed'}"
                branch = stats["sources"][name]["branches"].setdefault(branch_id, {"role": query["role"], "level": query["branch"], "query": query["query"], "fetched_count": 0, "passed_count": 0, "show_count": 0})
                try:
                    supports_queries = bool(getattr(source["adapter"], "supports_queries", False))
                    fetched_now = False
                    if not supports_queries and source_cache is not None:
                        source_jobs = source_cache
                    else:
                        source_jobs = source["adapter"].fetch(source.get("url"), query=query["query"]) if supports_queries else source["adapter"].fetch(source.get("url"))
                        fetched_now = True
                        if not supports_queries:
                            source_cache = source_jobs
                        if source.get("source_id"):
                            update_custom_source_status(source["source_id"], "ACTIVE")
                    if fetched_now:
                        stats["sources"][name]["raw_fetched"] += len(source_jobs)
                    filtered_jobs = [job for job in source_jobs if query_matches_job(job, query)]
                    unique_jobs = []
                    for job in filtered_jobs:
                        if vacancy_dedupe_keys(job).intersection(source_seen_keys):
                            continue
                        source_seen_keys.update(vacancy_dedupe_keys(job))
                        unique_jobs.append(job)
                    branch["fetched_count"] = len(unique_jobs)
                    stats["sources"][name]["fetched"] += len(unique_jobs)
                    new_pool_jobs = []
                    for job in unique_jobs:
                        job_keys = vacancy_dedupe_keys(job)
                        if job_keys.intersection(pool_seen_keys):
                            continue
                        pool_seen_keys.update(job_keys)
                        new_pool_jobs.append(job)
                    all_jobs.extend((job, name, branch_id) for job in new_pool_jobs)
                    stats["fetched"] = len(all_jobs)
                    source_level_jobs.extend(unique_jobs)
                    update_run_progress(run_id, stats)
                except UnsupportedStructureError as exc:
                    if source.get("source_id"):
                        update_custom_source_status(source["source_id"], "NEEDS_ADAPTER", str(exc))
                    stats["sources"][name]["status"] = "NEEDS_ADAPTER"
                    stats["sources"][name]["errors"] += 1
                    stats["errors"].append(f"{name}: {type(exc).__name__}: {exc}")
                    break
                except SourceBlockedError as exc:
                    if source.get("source_id"):
                        update_custom_source_status(source["source_id"], "BLOCKED", str(exc))
                    stats["sources"][name]["status"] = "BLOCKED"
                    stats["sources"][name]["errors"] += 1
                    stats["errors"].append(f"{name}: {type(exc).__name__}: {exc}")
                    break
                except httpx.HTTPError as exc:
                    if source.get("source_id"):
                        update_custom_source_status(source["source_id"], "ERROR", str(exc))
                    stats["sources"][name]["status"] = "ERROR"
                    stats["sources"][name]["errors"] += 1
                    stats["errors"].append(f"{name}: {type(exc).__name__}: {exc}")
                    break
                except Exception as exc:
                    if source.get("source_id"):
                        update_custom_source_status(source["source_id"], "ERROR", str(exc))
                    stats["sources"][name]["status"] = "ERROR"
                    stats["sources"][name]["errors"] += 1
                    stats["errors"].append(f"{name}: {type(exc).__name__}: {exc}")
                    break
              if len(dedupe_jobs([(job, name) for job in source_level_jobs])) >= SEARCH_MIN_RESULTS_PER_SOURCE:
                  break
            update_run_progress(run_id, stats, error_text="\n".join(stats["errors"][:50]) or None)

        ai_queue: list[tuple[dict, str, str]] = []
        for job, source_name, branch_id in dedupe_jobs(all_jobs):
            source_metrics = stats["sources"][source_name]
            branch_metrics = source_metrics["branches"][branch_id]
            try:
                allowed, _constraint_reason = hard_strategy_filter(strategy, job)
                if not allowed:
                    stats["prefiltered"] += 1
                    source_metrics["prefiltered"] += 1
                    update_run_progress(run_id, stats, error_text="\n".join(stats["errors"][:50]) or None)
                    continue
                prefilter = prefilter_vacancy(candidate, job)
                if prefilter["decision"] == "PREFILTER_SKIP":
                    stats["prefiltered"] += 1
                    source_metrics["prefiltered"] += 1
                    update_run_progress(run_id, stats, error_text="\n".join(stats["errors"][:50]) or None)
                    continue
                source_metrics["passed_prefilter"] += 1
                branch_metrics["passed_count"] += 1
                vacancy_id, is_new = upsert_vacancy(job)
                if is_new:
                    stats["new"] += 1
                if not existing_match(candidate_id, vacancy_id):
                    job["_vacancy_id"] = vacancy_id
                    ai_queue.append((job, source_name, branch_id))
            except Exception as exc:
                source_metrics["errors"] += 1
                stats["errors"].append(f"{job.get('source')}:{job.get('external_id')}: {type(exc).__name__}: {exc}")
            update_run_progress(run_id, stats, error_text="\n".join(stats["errors"][:50]) or None)

        ai_queue.sort(key=lambda item: cheap_priority_score(candidate, item[0]), reverse=True)
        with ThreadPoolExecutor(max_workers=AI_CONCURRENCY, thread_name_prefix="ai-match") as executor:
            futures = {executor.submit(analyze_match, candidate, job): (job, source_name, branch_id) for job, source_name, branch_id in ai_queue}
            for future in as_completed(futures):
                job, source_name, branch_id = futures[future]
                source_metrics = stats["sources"][source_name]
                branch_metrics = source_metrics["branches"][branch_id]
                try:
                    result = future.result()
                    save_match(candidate_id, job["_vacancy_id"], result)
                    stats["analyzed"] += 1
                    source_metrics["analyzed"] += 1
                    stats[result["decision"]] += 1
                    if feed_eligible(result):
                        stats["SHOW"] += 1
                        source_metrics["show"] += 1
                        branch_metrics["show_count"] += 1
                except Exception as exc:
                    source_metrics["errors"] += 1
                    stats["errors"].append(f"{job.get('source')}:{job.get('external_id')}: {type(exc).__name__}: {exc}")
                update_run_progress(run_id, stats, error_text="\n".join(stats["errors"][:50]) or None)

        update_run_progress(run_id, stats, status="done", error_text="\n".join(stats["errors"][:50]) or None, finish=True)
    except Exception as exc:
        message = f"{type(exc).__name__}: {exc}"
        stats["errors"].append(message)
        try:
            update_run_progress(run_id, stats, status="failed", error_text="\n".join(stats["errors"][:50]), finish=True)
        except Exception:
            pass


def _process_agent_run(run_id: int, candidate_id: int, candidate: dict) -> None:
    strategy = candidate.get("search_strategy") or build_search_strategy(candidate)
    sources = selected_sources(candidate_id)
    source_map = {item["name"]: item for item in sources if item.get("adapter") and item.get("status") == "ACTIVE"}
    source_cache: dict[str, list[dict]] = {}
    web_router = ToolRouter(
        ToolRegistry([ExaMcpBackend(), ConfiguredSearchBackend(), JinaReaderBackend()]),
        max_results=SEARCH_WEB_MAX_RESULTS,
        retries=SEARCH_WEB_RETRIES,
    )
    available_web_tools = web_router.available_tools() if SEARCH_WEB_TOOLS_ENABLED else set()
    retrieved_keys: set[tuple[str, ...]] = set()
    local_errors: list[str] = []
    stats = {"fetched": 0, "new": 0, "prefiltered": 0, "analyzed": 0, "APPLY": 0, "SKIP": 0,
             "NEED_INFO": 0, "SHOW": 0, "errors": [], "sources": {},
             "source_checked_count": 0, "search_directions_count": 0,
             "inspected_count": 0, "strong_match_count": 0, "ai_calls": 0}
    for source in sources:
        stats["sources"][source["name"]] = {"status": source["status"], "url": source.get("url"),
            "detected_type": source.get("detected_type"), "raw_fetched": 0, "fetched": 0,
            "passed_prefilter": 0, "prefiltered": 0, "analyzed": 0, "show": 0, "errors": 0,
            "branches": {}}
    for virtual_name in AGENT_VIRTUAL_SOURCES:
        stats["sources"].setdefault(virtual_name, {"status": "BLOCKED" if virtual_name == "telegram" else "AVAILABLE", "url": None,
            "detected_type": virtual_name, "raw_fetched": 0, "fetched": 0, "passed_prefilter": 0,
            "prefiltered": 0, "analyzed": 0, "show": 0, "errors": 0, "branches": {}})
    if SEARCH_WEB_TOOLS_ENABLED:
        for virtual_name in AGENT_WEB_SOURCES:
            tool_status = "ACTIVE" if (
                virtual_name == "read_web_page" and "read_web_page" in available_web_tools
                or virtual_name in {"web_search", "discover_company", "search_company_careers"}
                and "web_search" in available_web_tools
            ) else "UNAVAILABLE"
            stats["sources"].setdefault(virtual_name, {"status": tool_status, "url": None,
                "detected_type": "web_tool", "raw_fetched": 0, "fetched": 0, "passed_prefilter": 0,
                "prefiltered": 0, "analyzed": 0, "show": 0, "errors": 0, "branches": {}})

    def progress(agent_stats: dict) -> None:
        stats["source_checked_count"] = agent_stats["source_checked_count"]
        stats["search_directions_count"] = agent_stats["search_directions_count"]
        stats["inspected_count"] = agent_stats["inspected_count"]
        stats["strong_match_count"] = agent_stats["strong_match_count"]
        stats["ai_calls"] = agent_stats["ai_calls"]
        stats["current_step"] = agent_stats.get("current_step")
        stats["current_source"] = agent_stats.get("current_source")
        stats["current_query"] = agent_stats.get("current_query")
        stats["errors"] = local_errors + list(agent_stats["errors"])
        update_run_progress(run_id, stats, error_text="\n".join(stats["errors"][:50]) or None)

    source_names = [*source_map]
    if any(getattr(item.get("adapter"), "source_type", "") in {"greenhouse", "lever", "ashby", "workable", "smartrecruiters"}
           for item in source_map.values()):
        source_names.append("company_careers")
    if SEARCH_WEB_TOOLS_ENABLED:
        if "web_search" in available_web_tools:
            source_names.extend(["web_search", "discover_company"])
            if source_map:
                source_names.append("search_company_careers")
        if "read_web_page" in available_web_tools:
            source_names.append("read_web_page")

    def initial_plan() -> list[dict]:
        return plan_agent_hypotheses(candidate, strategy, source_names, run_id=run_id, candidate_id=candidate_id)

    def follow_up_plan(previous: dict, feedback: dict) -> list[dict]:
        feedback = {**feedback, "previous_hypothesis": previous}
        return plan_agent_hypotheses(candidate, strategy, source_names, feedback, run_id=run_id, candidate_id=candidate_id)

    def sample(job: dict, reason: str | None = None) -> dict:
        item = {key: job.get(key) for key in ("title", "company", "location", "salary_text", "source_url")}
        if reason:
            item["reason"] = reason
        return item

    def search_source(hypothesis: dict) -> dict:
        source_name = hypothesis["source"]
        if source_name == "telegram":
            return {"source": source_name, "query": hypothesis["query"], "filters": hypothesis.get("filters", {}),
                    "total_found": 0, "top_samples": [], "rejected_samples": [],
                    "quality_reasons": ["Telegram tool is BLOCKED until MTProto credentials are configured"],
                    "source_quality": "blocked", "jobs": []}
        if SEARCH_WEB_TOOLS_ENABLED and source_name in AGENT_WEB_SOURCES:
            query = hypothesis["query"]
            if source_name == "web_search":
                result = web_router.web_search(query, hypothesis.get("filters") or {})
            elif source_name == "discover_company":
                result = web_router.discover_company(query)
            elif source_name == "read_web_page":
                result = web_router.read_web_page(query)
            else:
                def fetch_adapter(ats_name: str, url: str) -> list[dict]:
                    for item in source_map.values():
                        adapter = item.get("adapter")
                        if getattr(adapter, "source_type", "") == ats_name:
                            return adapter.fetch(url)
                    return []
                result = web_router.search_company_careers(query, fetch_adapter)
            items = result.items[:AGENT_SOURCE_LIMIT]
            jobs = []
            for item in items:
                if source_name == "search_company_careers" and item.get("title"):
                    job = dict(item)
                elif source_name in {"web_search", "discover_company"} and item.get("url"):
                    job = {"external_id": item["url"], "title": item.get("title") or query,
                           "company": item.get("company"), "location": None,
                           "description": item.get("snippet") or "", "source_url": item["url"],
                           "source": item.get("source") or "web_discovery", "salary_text": None,
                           "published_at": None, "raw_json": item}
                else:
                    continue
                job["_agent_source"] = source_name
                job["_agent_branch"] = f"web:{hypothesis.get('branch') or 'target'}:{query}"
                job["_agent_filters"] = hypothesis.get("filters") or {}
                job["_agent_query"] = query
                jobs.append(job)
            source_metrics = stats["sources"][source_name]
            source_metrics["raw_fetched"] += len(result.items)
            source_metrics["fetched"] += len(jobs)
            stats["fetched"] += len(jobs)
            branch_id = f"web:{hypothesis.get('branch') or 'target'}:{query}"
            source_metrics["branches"].setdefault(branch_id, {"role": hypothesis.get("role"), "level": hypothesis.get("branch", "target"), "query": query, "fetched_count": len(jobs), "passed_count": 0, "show_count": 0})
            return {"source": source_name, "query": query, "filters": hypothesis.get("filters", {}),
                    "total_found": len(result.items), "top_samples": [sample(job) for job in jobs[:5]],
                    "rejected_samples": [], "quality_reasons": [result.error] if result.error else [],
                    "source_quality": "good" if jobs else ("unavailable" if result.status == "UNAVAILABLE" else "weak"), "jobs": jobs}
        if source_name == "company_careers":
            jobs = []
            rejected = []
            for ats_name, ats_source in source_map.items():
                if getattr(ats_source["adapter"], "source_type", "") not in {"greenhouse", "lever", "ashby", "workable", "smartrecruiters"}:
                    continue
                try:
                    ats_jobs = source_cache.get(ats_name)
                    if ats_jobs is None:
                        ats_jobs = ats_source["adapter"].fetch(ats_source.get("url"))
                        source_cache[ats_name] = ats_jobs
                        stats["sources"][ats_name]["raw_fetched"] += len(ats_jobs)
                    for job in ats_jobs:
                        if not agent_role_relevance(job, hypothesis):
                            continue
                        allowed, reason = hard_strategy_filter(strategy, job)
                        if not allowed:
                            rejected.append(sample(job, reason))
                            continue
                        jobs.append(job)
                except Exception as exc:
                    local_errors.append(f"{ats_name}: {type(exc).__name__}: {exc}")
                    stats["sources"][ats_name]["errors"] += 1
            jobs = sorted(jobs, key=lambda item: cheap_priority_score(candidate, item), reverse=True)[:AGENT_SOURCE_LIMIT]
            branch_id = f"{hypothesis.get('branch') or 'target'}:{hypothesis.get('role') or hypothesis['query']}"
            virtual_metrics = stats["sources"][source_name]
            virtual_metrics["fetched"] += len(jobs)
            virtual_metrics["branches"].setdefault(branch_id, {"role": hypothesis.get("role"), "level": hypothesis.get("branch", "target"), "query": hypothesis["query"], "fetched_count": len(jobs), "passed_count": 0, "show_count": 0})
            for job in jobs:
                job["_agent_source"] = "company_careers"
                job["_agent_branch"] = branch_id
                job["_agent_filters"] = hypothesis.get("filters") or {}
                job["_agent_query"] = hypothesis["query"]
            return {"source": source_name, "query": hypothesis["query"], "filters": hypothesis.get("filters", {}),
                    "total_found": len(jobs), "top_samples": [sample(job) for job in jobs[:5]],
                    "rejected_samples": rejected[:5],
                    "quality_reasons": [] if jobs else ["ATS boards returned no relevant results"],
                    "source_quality": "good" if jobs else "weak", "jobs": jobs}
        source = source_map.get(source_name)
        if not source:
            raise UnsupportedStructureError(f"Unknown source selected by agent: {source_name}")
        adapter = source["adapter"]
        supports_queries = bool(getattr(adapter, "supports_queries", False))
        if not supports_queries and source_name in source_cache:
            jobs = source_cache[source_name]
        else:
            jobs = adapter.fetch(source.get("url"), query=hypothesis["query"]) if supports_queries else adapter.fetch(source.get("url"))
            if not supports_queries:
                source_cache[source_name] = jobs
            stats["sources"][source_name]["raw_fetched"] += len(jobs)
        filtered = []
        rejected = []
        for job in jobs:
            if not agent_role_relevance(job, hypothesis):
                continue
            allowed, reason = hard_strategy_filter(strategy, job)
            if not allowed:
                rejected.append(sample(job, reason))
                continue
            key = vacancy_key(job)
            if key in retrieved_keys:
                continue
            retrieved_keys.add(key)
            filtered.append(job)
            if len(filtered) >= AGENT_SOURCE_LIMIT:
                break
        source_metrics = stats["sources"][source_name]
        source_metrics["fetched"] += len(filtered)
        branch_id = f"{hypothesis.get('branch') or 'target'}:{hypothesis.get('role') or hypothesis['query']}"
        branch = source_metrics["branches"].setdefault(branch_id, {"role": hypothesis.get("role"), "level": hypothesis.get("branch", "target"), "query": hypothesis["query"], "fetched_count": 0, "passed_count": 0, "show_count": 0})
        branch["fetched_count"] += len(filtered)
        branch["rejected_samples"] = rejected[:5]
        branch["source_quality"] = "good" if len(filtered) >= 3 else "weak"
        for job in filtered:
            job["_agent_source"] = source_name
            job["_agent_branch"] = branch_id
            job["_agent_filters"] = hypothesis.get("filters") or {}
            job["_agent_query"] = hypothesis["query"]
        stats["fetched"] += len(filtered)
        ranked = sorted(filtered, key=lambda item: cheap_priority_score(candidate, item), reverse=True)
        branch["top_samples"] = [sample(job) for job in ranked[:5]]
        return {"source": source_name, "query": hypothesis["query"], "filters": hypothesis.get("filters", {}),
                "total_found": len(ranked), "top_samples": [sample(job) for job in ranked[:5]],
                "rejected_samples": rejected[:5],
                "quality_reasons": [] if ranked else ["query returned no relevant vacancies", "try another role, query or source"],
                "source_quality": "good" if len(ranked) >= 3 else "weak", "jobs": ranked}

    def inspect_vacancy(job: dict) -> dict | None:
        source_metrics = stats["sources"][job["_agent_source"]]
        branch_metrics = source_metrics["branches"][job["_agent_branch"]]
        filters = job.get("_agent_filters") or {}
        effective_strategy = dict(strategy)
        if filters.get("remote_only") is not None:
            effective_strategy["remote_only"] = filters["remote_only"]
        if filters.get("geography"):
            effective_strategy["allowed_locations"] = filters["geography"]
        if filters.get("excluded_roles"):
            effective_strategy["excluded_roles"] = list(dict.fromkeys([*(strategy.get("excluded_roles") or []), *filters["excluded_roles"]]))
        if filters.get("salary_min") is not None:
            effective_strategy["salary_constraints"] = str(filters["salary_min"])
        allowed, reason = hard_strategy_filter(effective_strategy, job)
        if allowed and filters.get("salary_type") == "fixed":
            salary_text = str(job.get("salary_text") or "").lower()
            if re.search(r"commission[- ]only|variable[- ]only|bonus[- ]only|только процент|только комис", salary_text):
                allowed, reason = False, "VARIABLE_COMPENSATION"
        if not allowed:
            stats["prefiltered"] += 1
            source_metrics["prefiltered"] += 1
            return None
        prefilter = prefilter_vacancy(candidate, job)
        if prefilter["decision"] == "PREFILTER_SKIP":
            stats["prefiltered"] += 1
            source_metrics["prefiltered"] += 1
            return None
        try:
            vacancy_id, is_new = upsert_vacancy(job)
            if is_new:
                stats["new"] += 1
            if existing_match(candidate_id, vacancy_id):
                return None
            job["_vacancy_id"] = vacancy_id
            source_metrics["passed_prefilter"] += 1
            branch_metrics["passed_count"] += 1
            return job
        except Exception as exc:
            source_metrics["errors"] += 1
            local_errors.append(f"{job.get('source')}:{job.get('external_id')}: {type(exc).__name__}: {exc}")
            return None

    def evaluate_vacancy(job: dict) -> dict:
        return analyze_match(candidate, job, run_id=run_id, candidate_id=candidate_id)

    def persist_match(job: dict, result: dict) -> None:
        save_match(candidate_id, job["_vacancy_id"], result)
        source_metrics = stats["sources"][job["_agent_source"]]
        branch_metrics = source_metrics["branches"][job["_agent_branch"]]
        stats["analyzed"] += 1
        source_metrics["analyzed"] += 1
        stats[result["decision"]] += 1
        if feed_eligible(result):
            stats["SHOW"] += 1
            stats["strong_match_count"] += 1
            source_metrics["show"] += 1
            branch_metrics["show_count"] += 1

    loop = AgentSearchLoop(
        limits=AgentLimits(max_steps=AGENT_MAX_STEPS, max_queries=AGENT_MAX_QUERIES,
                           max_inspected=AGENT_MAX_INSPECTED, max_ai_calls=AGENT_MAX_AI_CALLS,
                           max_duration_seconds=AGENT_MAX_DURATION_SECONDS,
                           max_followup_plans=AGENT_MAX_FOLLOWUP_PLANS,
                           max_candidates_per_query=AGENT_MAX_CANDIDATES_PER_QUERY),
        initial_plan=initial_plan, follow_up_plan=follow_up_plan, search_source=search_source,
        inspect_vacancy=inspect_vacancy, evaluate_vacancy=evaluate_vacancy,
        save_match=persist_match, is_strong_match=lambda result: feed_eligible(result) and int(result.get("match_score") or 0) >= 80, on_progress=progress,
    )
    loop.run()
    update_run_progress(run_id, stats, status="done", error_text="\n".join(stats["errors"][:50]) or None, finish=True)


def process_run(run_id: int, candidate_id: int, search_request: dict | None = None):
    try:
        candidate = get_candidate(candidate_id)
        request = build_search_request(search_request)
        context = build_candidate_search_context(candidate, request)
        candidate["search_context"] = context
        candidate["search_request"] = context["request"]
        candidate["search_strategy"] = context["effective_strategy"]
        strategy = context["effective_strategy"]
        has_roles = any(strategy.get(key) for key in ("target_roles", "adjacent_roles", "broader_roles"))
        if AGENT_ENABLED and has_roles:
            _process_agent_run(run_id, candidate_id, candidate)
        else:
            _process_run_legacy(run_id, candidate_id, candidate)
    except Exception as exc:
        try:
            update_run_progress(run_id, {"fetched": 0, "new": 0, "prefiltered": 0, "analyzed": 0, "APPLY": 0, "SKIP": 0, "NEED_INFO": 0, "SHOW": 0, "errors": [f"{type(exc).__name__}: {exc}"], "sources": {}}, status="failed", error_text=f"{type(exc).__name__}: {exc}", finish=True)
        except Exception:
            pass


def get_run(run_id: int) -> dict:
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT id,status,fetched_count,prefiltered_count,analyzed_count,apply_count,skip_count,
                   need_info_count,show_count,error_count,source_checked_count,search_directions_count,
                   inspected_count,strong_match_count,source_metrics,started_at,finished_at,
                   last_progress_at,last_error,planner_calls,followup_calls,vacancy_ai_calls,total_llm_calls,
                   input_tokens,output_tokens,total_tokens,estimated_cost_usd,
                   current_step,current_source,current_query
            FROM search_runs WHERE id=%s
        """, (run_id,))
        row = cur.fetchone()
    if not row:
        raise HTTPException(404, "Search run not found")
    return run_payload(row)


@app.get("/health")
def health():
    return {"status": "ok", "model": OPENROUTER_MODEL, "sources": source_registry.builtin_names}


@app.post("/sources/check")
def check_source(payload: dict):
    url = str(payload.get("url") or "").strip()
    detected_type = detect_custom_type(url)
    adapter = adapter_for_url(url)
    if not detected_type or not adapter:
        return {"status": "NEEDS_ADAPTER", "detected_type": detected_type, "fetched_count": 0, "error": "This source is not supported yet"}
    try:
        jobs = adapter.fetch(url)
        return {"status": "ACTIVE", "detected_type": detected_type, "fetched_count": len(jobs), "error": None}
    except UnsupportedStructureError as exc:
        return {"status": "NEEDS_ADAPTER", "detected_type": detected_type, "fetched_count": 0, "error": str(exc)}
    except SourceBlockedError as exc:
        return {"status": "BLOCKED", "detected_type": detected_type, "fetched_count": 0, "error": str(exc)}
    except httpx.HTTPError as exc:
        return {"status": "ERROR", "detected_type": detected_type, "fetched_count": 0, "error": str(exc)}
    except Exception as exc:
        return {"status": "ERROR", "detected_type": detected_type, "fetched_count": 0, "error": str(exc)}


@app.post("/run")
def run(background_tasks: BackgroundTasks, candidate_id: int | None = None, body: dict | None = Body(default=None)):
    search_request = build_search_request(body)
    ids = [candidate_id] if candidate_id is not None else list_ready_candidates()
    if not ids:
        raise HTTPException(409, "No candidates with completed profile and search preferences")
    sources = ["remotive", "arbeitnow"]
    runs = []
    for cid in ids:
        run_id, should_start = create_search_run(cid, sources, search_request)
        if should_start:
            background_tasks.add_task(process_run, run_id, cid, search_request)
        runs.append({"run_id": run_id, "status": "running"})
    return runs[0] if candidate_id is not None or len(runs) == 1 else {"runs": runs}


@app.get("/runs/latest")
def latest_run(candidate_id: int):
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT id,status,fetched_count,prefiltered_count,analyzed_count,apply_count,skip_count,
                   need_info_count,show_count,error_count,source_checked_count,search_directions_count,
                   inspected_count,strong_match_count,source_metrics,started_at,finished_at,
                   last_progress_at,last_error,planner_calls,followup_calls,vacancy_ai_calls,total_llm_calls,
                   input_tokens,output_tokens,total_tokens,estimated_cost_usd,
                   current_step,current_source,current_query
            FROM search_runs WHERE candidate_id=%s ORDER BY id DESC LIMIT 1
        """, (candidate_id,))
        row = cur.fetchone()
    if not row:
        raise HTTPException(404, "Search run not found")
    return run_payload(row)


@app.get("/runs/{run_id}")
def run_status(run_id: int):
    return get_run(run_id)


@app.get("/matches")
def matches(candidate_id: int, decision: str = "APPLY", limit: int = 30):
    decision = decision.upper()
    limit = max(1, min(100, limit))
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT v.id,v.title,v.company,v.location,v.salary_text,v.source_url,v.source,m.match_score,m.decision,m.reasons,m.missing_requirements,m.created_at
            FROM vacancy_matches m
            JOIN vacancies v ON v.id=m.vacancy_id
            WHERE m.candidate_id=%s AND m.decision=%s
            ORDER BY m.match_score DESC,m.created_at DESC
            LIMIT %s
        """, (candidate_id, decision, limit))
        rows = cur.fetchall()
    return {"items": [
        {"vacancy_id":r[0],"title":r[1],"company":r[2],"location":r[3],"salary":r[4],"url":r[5],"source":r[6],"score":r[7],"decision":r[8],"reasons":r[9],"missing":r[10],"matched_at":r[11]}
        for r in rows
    ]}
