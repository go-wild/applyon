import hashlib
import html
import json
import os
import re
from datetime import datetime, timezone
from typing import Any

import httpx
import psycopg
from bs4 import BeautifulSoup
from fastapi import FastAPI, HTTPException
from openai import OpenAI

DATABASE_URL = os.environ["DATABASE_URL"]
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "").strip()
OPENROUTER_MODEL = os.environ.get("OPENROUTER_MODEL", "openrouter/free").strip()
REQUEST_TIMEOUT = float(os.environ.get("SEARCH_HTTP_TIMEOUT", "25"))
MAX_JOBS_PER_SOURCE = int(os.environ.get("MAX_JOBS_PER_SOURCE", "100"))
MAX_DESCRIPTION_CHARS = int(os.environ.get("MAX_DESCRIPTION_CHARS", "12000"))

app = FastAPI(title="ApplyOn Search Engine", version="0.2.0")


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


def fetch_remotive() -> list[dict]:
    url = "https://remotive.com/api/remote-jobs"
    with httpx.Client(timeout=REQUEST_TIMEOUT, follow_redirects=True) as client:
        r = client.get(url, params={"limit": MAX_JOBS_PER_SOURCE})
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


def get_candidate(candidate_id: int) -> dict:
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT id, profile_json, search_preferences FROM candidate_profiles WHERE id=%s", (candidate_id,))
        row = cur.fetchone()
        if not row:
            raise HTTPException(404, "candidate not found")
        cur.execute("SELECT fact_key, fact_value, confidence FROM verified_facts WHERE candidate_id=%s ORDER BY id", (candidate_id,))
        facts = [{"key": k, "value": v, "confidence": float(c) if c is not None else None} for k, v, c in cur.fetchall()]
    return {"id": row[0], "profile": row[1] or {}, "preferences": row[2] or {}, "verified_facts": facts}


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


def analyze_match(candidate: dict, job: dict) -> dict:
    if not OPENROUTER_API_KEY:
        raise RuntimeError("OPENROUTER_API_KEY is missing")
    client = OpenAI(api_key=OPENROUTER_API_KEY, base_url="https://openrouter.ai/api/v1")
    prompt = f"""
You are the decision engine of an autonomous job-search agent.
Decide whether this candidate should apply to the vacancy.
Use ONLY candidate data supplied below. Never invent experience.
Return ONLY valid JSON, no markdown.

Output schema:
{{
  "decision": "APPLY" | "SKIP" | "NEED_INFO",
  "match_score": integer 0-100,
  "reasons": [string],
  "missing_requirements": [string],
  "blocking_questions": [string],
  "summary": string
}}

Decision rules:
- APPLY when the role is realistically suitable under the user's search preferences even if some nice-to-have requirements are missing.
- SKIP when a hard preference is violated, the role is clearly outside the candidate's realistic experience, or location/work authorization makes it unsuitable.
- NEED_INFO only when a missing fact prevents a truthful decision.
- Do not punish a candidate merely because the job title differs; compare responsibilities and transferable experience.
- Treat stated exclusions and work format/geography as hard constraints.
- Never claim skills or years of experience that are not supported.

CANDIDATE PROFILE:
{json.dumps(candidate['profile'], ensure_ascii=False)}

SEARCH PREFERENCES:
{json.dumps(candidate['preferences'], ensure_ascii=False)}

VERIFIED FACTS:
{json.dumps(candidate['verified_facts'], ensure_ascii=False)}

VACANCY:
Title: {job.get('title')}
Company: {job.get('company')}
Location: {job.get('location')}
Salary: {job.get('salary_text')}
Source: {job.get('source')}
Description:\n{(job.get('description') or '')[:MAX_DESCRIPTION_CHARS]}
"""
    response = client.chat.completions.create(
        model=OPENROUTER_MODEL,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.1,
    )
    raw = response.choices[0].message.content or ""
    raw = raw.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    try:
        result = json.loads(raw)
    except Exception:
        start, end = raw.find("{"), raw.rfind("}")
        if start < 0 or end <= start:
            raise RuntimeError(f"Model returned non-JSON: {raw[:500]}")
        result = json.loads(raw[start:end+1])
    decision = str(result.get("decision") or "NEED_INFO").upper()
    if decision not in {"APPLY", "SKIP", "NEED_INFO"}:
        decision = "NEED_INFO"
    try:
        score = max(0, min(100, int(result.get("match_score") or 0)))
    except Exception:
        score = 0
    result["decision"] = decision
    result["match_score"] = score
    return result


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
            INSERT INTO vacancy_matches(candidate_id,vacancy_id,match_score,decision,reasons,missing_requirements)
            VALUES(%s,%s,%s,%s,%s::jsonb,%s::jsonb)
            ON CONFLICT(candidate_id,vacancy_id)
            DO UPDATE SET match_score=EXCLUDED.match_score,
                          decision=EXCLUDED.decision,
                          reasons=EXCLUDED.reasons,
                          missing_requirements=EXCLUDED.missing_requirements,
                          created_at=NOW()
        """, (
            candidate_id, vacancy_id, result["match_score"], result["decision"],
            json.dumps(reasons, ensure_ascii=False), json.dumps(missing, ensure_ascii=False)
        ))
        conn.commit()


def run_for_candidate(candidate_id: int) -> dict:
    candidate = get_candidate(candidate_id)
    sources = ["remotive", "arbeitnow"]
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO search_runs(candidate_id,sources) VALUES(%s,%s::jsonb) RETURNING id", (candidate_id, json.dumps(sources)))
        run_id = cur.fetchone()[0]
        conn.commit()

    stats = {"run_id": run_id, "candidate_id": candidate_id, "fetched": 0, "new": 0, "analyzed": 0, "APPLY": 0, "SKIP": 0, "NEED_INFO": 0, "errors": []}
    try:
        all_jobs = []
        for name, fn in [("remotive", fetch_remotive), ("arbeitnow", fetch_arbeitnow)]:
            try:
                all_jobs.extend(fn())
            except Exception as exc:
                stats["errors"].append(f"{name}: {type(exc).__name__}: {exc}")
        stats["fetched"] = len(all_jobs)

        for job in all_jobs:
            try:
                vacancy_id, is_new = upsert_vacancy(job)
                if is_new:
                    stats["new"] += 1
                if existing_match(candidate_id, vacancy_id):
                    continue
                result = analyze_match(candidate, job)
                save_match(candidate_id, vacancy_id, result)
                stats["analyzed"] += 1
                stats[result["decision"]] += 1
            except Exception as exc:
                stats["errors"].append(f"{job.get('source')}:{job.get('external_id')}: {type(exc).__name__}: {exc}")

        with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
            cur.execute("""
                UPDATE search_runs SET status='done', fetched_count=%s,new_vacancies_count=%s,analyzed_count=%s,
                    apply_count=%s,skip_count=%s,need_info_count=%s,error_text=%s,finished_at=NOW()
                WHERE id=%s
            """, (stats["fetched"], stats["new"], stats["analyzed"], stats["APPLY"], stats["SKIP"], stats["NEED_INFO"], "\n".join(stats["errors"][:50]) or None, run_id))
            conn.commit()
        return stats
    except Exception as exc:
        with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
            cur.execute("UPDATE search_runs SET status='failed',error_text=%s,finished_at=NOW() WHERE id=%s", (f"{type(exc).__name__}: {exc}", run_id))
            conn.commit()
        raise


@app.get("/health")
def health():
    return {"status": "ok", "model": OPENROUTER_MODEL, "sources": ["remotive", "arbeitnow"]}


@app.post("/run")
def run(candidate_id: int | None = None):
    ids = [candidate_id] if candidate_id is not None else list_ready_candidates()
    if not ids:
        raise HTTPException(409, "No candidates with completed profile and search preferences")
    return {"results": [run_for_candidate(cid) for cid in ids]}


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
