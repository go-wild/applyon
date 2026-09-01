import hashlib
import hmac
import json
import os
import urllib.parse
import urllib.request
import urllib.error
import logging
from datetime import datetime, timezone
from typing import Any, Optional

import psycopg
from fastapi import FastAPI, File, Header, HTTPException, Query, UploadFile
from pydantic import BaseModel

DATABASE_URL = os.environ.get('DATABASE_URL', '').replace('+psycopg', '')
TELEGRAM_BOT_TOKEN = os.environ.get('TELEGRAM_BOT_TOKEN', '')
MINIAPP_DEV_MODE = os.environ.get('MINIAPP_DEV_MODE', 'false').lower() == 'true'
MINIAPP_DEV_CANDIDATE_ID = os.environ.get('MINIAPP_DEV_CANDIDATE_ID')
FEED_MATCH_THRESHOLD = int(os.environ.get('FEED_MATCH_THRESHOLD', '60'))
SEARCHER_URL = os.environ.get('SEARCHER_URL', 'http://searcher:8010').rstrip('/')
BUILTIN_SOURCE_NAMES = ['remotive', 'arbeitnow', 'remoteok', 'himalayas', 'working_nomads', 'we_work_remotely', 'jobspresso', 'remote_co', 'nodesk', 'djinni', 'getmatch']
DEFAULT_BUILTIN_SOURCE_NAMES = ['remotive', 'arbeitnow', 'remoteok', 'himalayas', 'working_nomads', 'we_work_remotely', 'jobspresso']
app = FastAPI(title='Job Agent API', version='0.2.0')
logger = logging.getLogger('applyon.dev_auth')
logger.setLevel(logging.INFO)

def normalize_remote_only(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    text = str(value or '').strip().lower().replace('ё', 'е')
    if not text:
        return None
    if any(term in text for term in ('гибрид', 'hybrid', 'офис', 'office', 'onsite', 'on-site', 'очно', 'vor ort')):
        return False
    if any(term in text for term in ('удален', 'удаленка', 'дистанцион', 'remote', 'fully remote', 'work from home', 'wfh')):
        return True
    if text in {'1', 'true', 'yes', 'да'}:
        return True
    if text in {'0', 'false', 'no', 'нет'}:
        return False
    return None

class VacancyIn(BaseModel):
    title: str
    company: Optional[str] = None
    description: str
    salary_text: Optional[str] = None
    location: Optional[str] = None
    source_url: Optional[str] = None

class DecisionIn(BaseModel):
    decision: str

class SourceSettingsIn(BaseModel):
    source_mode: str
    enabled_builtin_sources: list[str] = []

class CustomSourceIn(BaseModel):
    url: str

class CustomSourceToggleIn(BaseModel):
    enabled: bool

def verify_init_data(init_data: str) -> dict[str, Any]:
    if not init_data or not TELEGRAM_BOT_TOKEN:
        raise HTTPException(401, 'Telegram initData is required')
    values = dict(urllib.parse.parse_qsl(init_data, keep_blank_values=True))
    received_hash = values.pop('hash', '')
    data_check = '\n'.join(f'{key}={values[key]}' for key in sorted(values))
    secret = hmac.new(b'WebAppData', TELEGRAM_BOT_TOKEN.encode(), hashlib.sha256).digest()
    expected_hash = hmac.new(secret, data_check.encode(), hashlib.sha256).hexdigest()
    if not received_hash or not hmac.compare_digest(received_hash, expected_hash):
        raise HTTPException(401, 'Invalid Telegram initData')
    try:
        return json.loads(values.get('user', '{}'))
    except json.JSONDecodeError as exc:
        raise HTTPException(401, 'Invalid Telegram user data') from exc

def get_candidate_id(init_data: str | None, dev_candidate: str | None) -> int:
    if init_data:
        telegram_user = verify_init_data(init_data)
        telegram_id = telegram_user.get('id')
        if not telegram_id:
            raise HTTPException(401, 'Telegram user is missing')
        with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
            cur.execute('SELECT id FROM candidate_profiles WHERE telegram_user_id=%s OR user_id=(SELECT id FROM app_users WHERE telegram_user_id=%s)', (telegram_id, telegram_id))
            row = cur.fetchone()
        if not row:
            raise HTTPException(404, 'Candidate profile not found')
        return row[0]
    if not MINIAPP_DEV_MODE:
        raise HTTPException(401, 'Telegram initData is required')
    candidate_id = dev_candidate or MINIAPP_DEV_CANDIDATE_ID
    if candidate_id:
        resolved_id = int(candidate_id)
        logger.warning('DEV AUTH candidate_id=%s', resolved_id)
        return resolved_id
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute('SELECT id FROM candidate_profiles ORDER BY id LIMIT 1')
        row = cur.fetchone()
    if not row:
        raise HTTPException(404, 'No candidate profile available for dev mode')
    logger.warning('DEV AUTH candidate_id=%s', row[0])
    return row[0]

def candidate(init_data: str | None, dev_candidate: str | None) -> int:
    return get_candidate_id(init_data, dev_candidate)

def vacancy_row(row: tuple[Any, ...]) -> dict[str, Any]:
    return {'vacancy_id': row[0], 'title': row[1], 'company': row[2], 'location': row[3], 'salary': row[4], 'url': row[5], 'source': row[6], 'score': row[7], 'decision': row[8], 'reasons': row[9] or [], 'missing': row[10] or [], 'created_at': row[11], 'user_decision': row[12], 'favorite': row[13], 'description': row[14], 'published_at': row[15], 'hard_failures': row[16] or []}

CARD_SELECT = "v.id,v.title,v.company,v.location,v.salary_text,v.source_url,v.source,m.match_score,m.decision,m.reasons,m.missing_requirements,m.created_at,m.user_decision,m.favorite,v.description,v.published_at,m.hard_failures"

@app.get('/health')
def health(): return {'status': 'ok'}

@app.get('/api/cards')
def cards(limit: int = Query(100, ge=1, le=200), offset: int = Query(0, ge=0), x_telegram_init_data: str | None = Header(None), x_dev_candidate_id: str | None = Header(None)):
    cid = candidate(x_telegram_init_data, x_dev_candidate_id)
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute(f"SELECT {CARD_SELECT} FROM vacancy_matches m JOIN vacancies v ON v.id=m.vacancy_id WHERE m.candidate_id=%s AND COALESCE(m.hard_failures,'[]'::jsonb)='[]'::jsonb AND (m.decision='APPLY' OR m.decision='NEED_INFO' OR (m.decision='SKIP' AND m.match_score >= %s)) AND COALESCE(m.user_decision,'') <> 'DISLIKE' AND NOT EXISTS (SELECT 1 FROM applications a WHERE a.candidate_id=m.candidate_id AND a.vacancy_id=m.vacancy_id) ORDER BY m.match_score DESC NULLS LAST, COALESCE(v.published_at,v.found_at) DESC LIMIT %s OFFSET %s", (cid, FEED_MATCH_THRESHOLD, limit, offset))
        return {'items': [vacancy_row(row) for row in cur.fetchall()]}

@app.get('/api/vacancies/{vacancy_id}')
def vacancy(vacancy_id: int, x_telegram_init_data: str | None = Header(None), x_dev_candidate_id: str | None = Header(None)):
    cid = candidate(x_telegram_init_data, x_dev_candidate_id)
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute(f"SELECT {CARD_SELECT} FROM vacancy_matches m JOIN vacancies v ON v.id=m.vacancy_id WHERE m.candidate_id=%s AND v.id=%s", (cid, vacancy_id)); row = cur.fetchone()
    if not row: raise HTTPException(404, 'Vacancy not found')
    return vacancy_row(row)

@app.post('/api/vacancies/{vacancy_id}/decision')
def decision(vacancy_id: int, body: DecisionIn, x_telegram_init_data: str | None = Header(None), x_dev_candidate_id: str | None = Header(None)):
    cid = candidate(x_telegram_init_data, x_dev_candidate_id); value = body.decision.upper()
    if value not in {'DISLIKE', 'LIKE'}: raise HTTPException(400, 'Decision must be DISLIKE or LIKE')
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute("UPDATE vacancy_matches SET user_decision=%s,user_decided_at=NOW() WHERE candidate_id=%s AND vacancy_id=%s RETURNING vacancy_id", (value, cid, vacancy_id)); row = cur.fetchone(); conn.commit()
    if not row: raise HTTPException(404, 'Vacancy match not found')
    return {'vacancy_id': vacancy_id, 'user_decision': value}

@app.post('/api/vacancies/{vacancy_id}/undo')
def undo(vacancy_id: int, x_telegram_init_data: str | None = Header(None), x_dev_candidate_id: str | None = Header(None)):
    cid = candidate(x_telegram_init_data, x_dev_candidate_id)
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute("UPDATE vacancy_matches SET user_decision=NULL,user_decided_at=NULL WHERE candidate_id=%s AND vacancy_id=%s RETURNING vacancy_id", (cid, vacancy_id)); row = cur.fetchone(); conn.commit()
    if not row: raise HTTPException(404, 'Vacancy match not found')
    return {'vacancy_id': vacancy_id, 'user_decision': None}

@app.post('/api/vacancies/{vacancy_id}/favorite')
def favorite(vacancy_id: int, x_telegram_init_data: str | None = Header(None), x_dev_candidate_id: str | None = Header(None)):
    cid = candidate(x_telegram_init_data, x_dev_candidate_id)
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute("UPDATE vacancy_matches SET favorite=NOT favorite WHERE candidate_id=%s AND vacancy_id=%s RETURNING favorite", (cid, vacancy_id)); row = cur.fetchone(); conn.commit()
    if not row: raise HTTPException(404, 'Vacancy match not found')
    return {'vacancy_id': vacancy_id, 'favorite': row[0]}

@app.post('/api/vacancies/{vacancy_id}/apply')
def apply(vacancy_id: int, x_telegram_init_data: str | None = Header(None), x_dev_candidate_id: str | None = Header(None)):
    cid = candidate(x_telegram_init_data, x_dev_candidate_id)
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO applications(candidate_id,vacancy_id,status) SELECT %s,%s,'QUEUED' WHERE EXISTS (SELECT 1 FROM vacancy_matches WHERE candidate_id=%s AND vacancy_id=%s) ON CONFLICT DO NOTHING RETURNING id", (cid, vacancy_id, cid, vacancy_id)); row = cur.fetchone(); conn.commit()
    if not row: raise HTTPException(404, 'Vacancy match not found')
    return {'application_id': row[0], 'vacancy_id': vacancy_id, 'status': 'QUEUED'}

def list_for_candidate(path: str, init_data: str | None, dev_candidate: str | None):
    cid = candidate(init_data, dev_candidate)
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        if path == 'favorites': query = f"SELECT {CARD_SELECT} FROM vacancy_matches m JOIN vacancies v ON v.id=m.vacancy_id WHERE m.candidate_id=%s AND m.favorite=TRUE ORDER BY m.match_score DESC NULLS LAST, COALESCE(v.published_at,v.found_at) DESC"
        else: query = f"SELECT {CARD_SELECT},a.status FROM vacancy_matches m JOIN vacancies v ON v.id=m.vacancy_id JOIN applications a ON a.vacancy_id=v.id AND a.candidate_id=m.candidate_id WHERE m.candidate_id=%s ORDER BY a.created_at DESC"
        cur.execute(query, (cid,)); rows = cur.fetchall()
        items = [vacancy_row(row[:-1]) | {'status': row[-1]} for row in rows] if path == 'applications' else [vacancy_row(row) for row in rows]
        return {'items': items}

@app.get('/api/favorites')
def favorites(x_telegram_init_data: str | None = Header(None), x_dev_candidate_id: str | None = Header(None)): return list_for_candidate('favorites', x_telegram_init_data, x_dev_candidate_id)

@app.get('/api/applications')
def applications(x_telegram_init_data: str | None = Header(None), x_dev_candidate_id: str | None = Header(None)): return list_for_candidate('applications', x_telegram_init_data, x_dev_candidate_id)

@app.get('/api/stats')
def stats(x_telegram_init_data: str | None = Header(None), x_dev_candidate_id: str | None = Header(None)):
    cid = candidate(x_telegram_init_data, x_dev_candidate_id)
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FILTER (WHERE favorite),COUNT(*) FILTER (WHERE user_decision='DISLIKE'),(SELECT COUNT(*) FROM applications WHERE candidate_id=%s) FROM vacancy_matches WHERE candidate_id=%s", (cid, cid)); row = cur.fetchone()
    return {'favorites': row[0], 'dislikes': row[1], 'applications': row[2]}

@app.get('/api/profile')
def profile(x_telegram_init_data: str | None = Header(None), x_dev_candidate_id: str | None = Header(None)):
    cid = candidate(x_telegram_init_data, x_dev_candidate_id)
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute('SELECT id,full_name,profile_json,search_preferences FROM candidate_profiles WHERE id=%s', (cid,)); row = cur.fetchone()
        cur.execute('SELECT strategy_json FROM candidate_search_strategies WHERE candidate_id=%s', (cid,)); strategy = cur.fetchone()
    if not row: raise HTTPException(404, 'Profile not found')
    profile_data = row[2] or {}
    preferences = row[3] or {}
    strategy_data = dict(strategy[0] or {}) if strategy else {}
    explicit_remote = preferences.get('remote_only', profile_data.get('remote_only'))
    normalized_remote = normalize_remote_only(explicit_remote)
    if normalized_remote is None:
        normalized_remote = normalize_remote_only(preferences.get('work_format') or preferences.get('work_mode') or preferences.get('remote') or profile_data.get('work_format'))
    # Do not expose an old cached false value when the current profile has no
    # explicit work-format decision.
    if strategy_data:
        strategy_data['remote_only'] = normalized_remote
    return {'candidate_id': row[0], 'full_name': row[1], 'profile': profile_data, 'preferences': preferences, 'search_strategy': strategy_data or None}

def source_settings_payload(candidate_id: int):
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT source_mode,enabled_builtin_sources FROM candidate_source_settings WHERE candidate_id=%s", (candidate_id,))
        settings = cur.fetchone()
        cur.execute("SELECT id,url,enabled,status,detected_type,last_error,last_checked_at,last_fetched_count FROM custom_sources WHERE candidate_id=%s ORDER BY id", (candidate_id,))
        custom = cur.fetchall()
    return {
        'source_mode': settings[0] if settings else 'AUTO',
        'enabled_builtin_sources': settings[1] if settings else DEFAULT_BUILTIN_SOURCE_NAMES[:],
        'custom_sources': [{'id': row[0], 'url': row[1], 'enabled': row[2], 'status': row[3], 'detected_type': row[4], 'last_error': row[5], 'last_checked_at': row[6], 'last_fetched_count': row[7]} for row in custom],
    }

@app.get('/api/profile/sources')
def get_source_settings(x_telegram_init_data: str | None = Header(None), x_dev_candidate_id: str | None = Header(None)):
    return source_settings_payload(candidate(x_telegram_init_data, x_dev_candidate_id))

@app.put('/api/profile/sources')
def update_source_settings(body: SourceSettingsIn, x_telegram_init_data: str | None = Header(None), x_dev_candidate_id: str | None = Header(None)):
    cid = candidate(x_telegram_init_data, x_dev_candidate_id)
    mode = body.source_mode.upper()
    if mode not in {'AUTO', 'CUSTOM', 'MIXED'}: raise HTTPException(400, 'source_mode must be AUTO, CUSTOM or MIXED')
    enabled = sorted(set(body.enabled_builtin_sources) & set(BUILTIN_SOURCE_NAMES))
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute("""
            INSERT INTO candidate_source_settings(candidate_id,source_mode,enabled_builtin_sources)
            VALUES(%s,%s,%s::jsonb)
            ON CONFLICT(candidate_id) DO UPDATE SET source_mode=EXCLUDED.source_mode,enabled_builtin_sources=EXCLUDED.enabled_builtin_sources,updated_at=NOW()
        """, (cid, mode, json.dumps(enabled)))
        conn.commit()
    return source_settings_payload(cid)

@app.post('/api/profile/sources/custom')
def add_custom_source(body: CustomSourceIn, x_telegram_init_data: str | None = Header(None), x_dev_candidate_id: str | None = Header(None)):
    from urllib.parse import urlparse
    cid = candidate(x_telegram_init_data, x_dev_candidate_id)
    url = body.url.strip()
    parsed = urlparse(url)
    if parsed.scheme not in {'http', 'https'} or not parsed.netloc: raise HTTPException(400, 'Invalid source URL')
    host = parsed.hostname.lower() if parsed.hostname else ''
    detected = next((name for name in ('greenhouse', 'lever', 'ashby', 'workable', 'smartrecruiters') if name in host), None)
    if host in {'t.me', 'telegram.me', 'www.telegram.me'}: detected = 'telegram'
    status = 'NEEDS_ADAPTER'
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute("""
            INSERT INTO custom_sources(candidate_id,url,status,detected_type,last_checked_at)
            VALUES(%s,%s,%s,%s,NOW())
            ON CONFLICT(candidate_id,url) DO UPDATE SET enabled=TRUE,last_error=NULL,last_checked_at=NOW()
            RETURNING id,url,enabled,status,detected_type,last_error,last_checked_at
        """, (cid, url, status, detected))
        row = cur.fetchone(); conn.commit()
    return {'id': row[0], 'url': row[1], 'enabled': row[2], 'status': row[3], 'detected_type': row[4], 'last_error': row[5], 'last_checked_at': row[6]}

@app.patch('/api/profile/sources/custom/{source_id}')
def toggle_custom_source(source_id: int, body: CustomSourceToggleIn, x_telegram_init_data: str | None = Header(None), x_dev_candidate_id: str | None = Header(None)):
    cid = candidate(x_telegram_init_data, x_dev_candidate_id)
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute("UPDATE custom_sources SET enabled=%s WHERE id=%s AND candidate_id=%s RETURNING id,url,enabled,status,detected_type,last_error,last_checked_at", (body.enabled, source_id, cid))
        row = cur.fetchone(); conn.commit()
    if not row: raise HTTPException(404, 'Custom source not found')
    return {'id': row[0], 'url': row[1], 'enabled': row[2], 'status': row[3], 'detected_type': row[4], 'last_error': row[5], 'last_checked_at': row[6]}

@app.delete('/api/profile/sources/custom/{source_id}')
def delete_custom_source(source_id: int, x_telegram_init_data: str | None = Header(None), x_dev_candidate_id: str | None = Header(None)):
    cid = candidate(x_telegram_init_data, x_dev_candidate_id)
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM custom_sources WHERE id=%s AND candidate_id=%s RETURNING id", (source_id, cid)); row = cur.fetchone(); conn.commit()
    if not row: raise HTTPException(404, 'Custom source not found')
    return {'deleted': True, 'id': source_id}

@app.post('/api/profile/sources/custom/{source_id}/check')
def check_custom_source(source_id: int, x_telegram_init_data: str | None = Header(None), x_dev_candidate_id: str | None = Header(None)):
    cid = candidate(x_telegram_init_data, x_dev_candidate_id)
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute('SELECT url FROM custom_sources WHERE id=%s AND candidate_id=%s', (source_id, cid)); row = cur.fetchone()
    if not row: raise HTTPException(404, 'Custom source not found')
    request = urllib.request.Request(f'{SEARCHER_URL}/sources/check', data=json.dumps({'url': row[0]}).encode(), headers={'Content-Type': 'application/json'}, method='POST')
    try:
        with urllib.request.urlopen(request, timeout=35) as response:
            result = json.loads(response.read().decode())
    except (urllib.error.URLError, TimeoutError) as exc:
        result = {'status': 'ERROR', 'detected_type': None, 'fetched_count': 0, 'error': str(exc)}
    status = result.get('status') if result.get('status') in {'ACTIVE', 'UNSUPPORTED', 'NEEDS_ADAPTER', 'ERROR', 'BLOCKED'} else 'ERROR'
    error = result.get('error')
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute('UPDATE custom_sources SET status=%s,detected_type=%s,last_error=%s,last_checked_at=NOW(),last_fetched_count=%s WHERE id=%s AND candidate_id=%s', (status, result.get('detected_type'), error, int(result.get('fetched_count') or 0), source_id, cid)); conn.commit()
    return {'status': status, 'detected_type': result.get('detected_type'), 'fetched_count': int(result.get('fetched_count') or 0), 'error': error}

@app.post('/resume/upload')
async def upload_resume(file: UploadFile = File(...)): return {'filename': file.filename, 'status': 'received', 'next': 'resume_parser'}

@app.post('/vacancies/analyze')
def analyze_vacancy(vacancy: VacancyIn): return {'title': vacancy.title, 'company': vacancy.company, 'decision': 'NEED_PROFILE', 'match_score': None}
