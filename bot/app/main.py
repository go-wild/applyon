import asyncio
import json
import os
import re
from pathlib import Path

import psycopg
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import Message
from docx import Document
from openai import OpenAI
from pypdf import PdfReader

BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
DATABASE_URL = os.environ["DATABASE_URL"]
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "").strip()
OPENROUTER_MODEL = os.environ.get("OPENROUTER_MODEL", "openrouter/free").strip()
RESUME_DIR = Path(os.environ.get("RESUME_DIR", "/data/resumes"))
RESUME_DIR.mkdir(parents=True, exist_ok=True)

MAX_FILE_BYTES = 15 * 1024 * 1024
MAX_EXTRACTED_CHARS = 120_000
MAX_AI_CHARS = 55_000

dp = Dispatcher()


def normalize_text(text: str) -> str:
    text = text.replace("\x00", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n[ \t]+", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_pdf_text(path: Path) -> str:
    reader = PdfReader(str(path))
    chunks = []
    for page in reader.pages:
        page_text = page.extract_text() or ""
        if page_text.strip():
            chunks.append(page_text)
    return normalize_text("\n\n".join(chunks))[:MAX_EXTRACTED_CHARS]


def extract_docx_text(path: Path) -> str:
    doc = Document(str(path))
    chunks = []
    for paragraph in doc.paragraphs:
        if paragraph.text.strip():
            chunks.append(paragraph.text)
    for table in doc.tables:
        for row in table.rows:
            cells = [normalize_text(cell.text) for cell in row.cells if cell.text.strip()]
            if cells:
                chunks.append(" | ".join(cells))
    return normalize_text("\n".join(chunks))[:MAX_EXTRACTED_CHARS]


def upsert_user(message: Message) -> tuple[int, int]:
    user = message.from_user
    if not user:
        raise RuntimeError("Telegram user is missing")
    with psycopg.connect(DATABASE_URL) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO app_users (telegram_user_id, telegram_username, first_name, last_name)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (telegram_user_id)
                DO UPDATE SET telegram_username=EXCLUDED.telegram_username,
                              first_name=EXCLUDED.first_name,
                              last_name=EXCLUDED.last_name,
                              updated_at=NOW()
                RETURNING id
                """,
                (user.id, user.username, user.first_name, user.last_name),
            )
            app_user_id = cur.fetchone()[0]
            full_name = " ".join(x for x in [user.first_name, user.last_name] if x)
            cur.execute(
                """
                INSERT INTO candidate_profiles (telegram_user_id, user_id, full_name)
                VALUES (%s, %s, %s)
                ON CONFLICT (user_id)
                DO UPDATE SET telegram_user_id=EXCLUDED.telegram_user_id,
                              full_name=CASE WHEN candidate_profiles.full_name IS NULL OR candidate_profiles.full_name=''
                                             THEN EXCLUDED.full_name ELSE candidate_profiles.full_name END,
                              updated_at=NOW()
                RETURNING id
                """,
                (user.id, app_user_id, full_name),
            )
            candidate_id = cur.fetchone()[0]
        conn.commit()
    return app_user_id, candidate_id


def save_resume(candidate_id: int, filename: str, path: Path, parsed_text: str, file_type: str) -> int:
    metadata = {"parser": "local-v1", "file_type": file_type, "character_count": len(parsed_text)}
    with psycopg.connect(DATABASE_URL) as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE resumes SET is_primary=FALSE WHERE candidate_id=%s", (candidate_id,))
            cur.execute(
                """
                INSERT INTO resumes (candidate_id, original_filename, storage_path, parsed_text, parsed_json, is_primary)
                VALUES (%s,%s,%s,%s,%s::jsonb,TRUE) RETURNING id
                """,
                (candidate_id, filename, str(path), parsed_text, json.dumps(metadata, ensure_ascii=False)),
            )
            resume_id = cur.fetchone()[0]
        conn.commit()
    return resume_id


def _extract_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            return json.loads(text[start:end + 1])
        raise


def analyze_resume_with_ai(parsed_text: str) -> dict:
    if not OPENROUTER_API_KEY:
        raise RuntimeError("OPENROUTER_API_KEY is missing")
    client = OpenAI(api_key=OPENROUTER_API_KEY, base_url="https://openrouter.ai/api/v1")
    prompt = f"""
You are the profile extraction engine for an autonomous job application agent.
Analyze ONLY the resume text below. Never invent facts. Unknown information must stay unknown.
Return valid JSON only, no markdown.

Required JSON shape:
{{
  "full_name": string|null,
  "headline": string|null,
  "summary": string|null,
  "languages": [{{"language": string, "level": string|null}}],
  "skills": [string],
  "tools": [string],
  "industries": [string],
  "roles": [string],
  "work_experience": [
    {{"company": string|null, "title": string, "start": string|null, "end": string|null,
      "responsibilities": [string], "achievements": [string]}}
  ],
  "education": [string],
  "verified_facts": [
    {{"key": "short_snake_case_key", "value": string|number|boolean|array, "confidence": number}}
  ],
  "prohibited_claims": [string],
  "clarification_questions": [
    {{"key": "short_snake_case_key", "question": "short question in Russian"}}
  ]
}}

Rules:
- verified_facts must be directly supported by the resume, not inferred.
- confidence is 0.0-1.0; use >=0.90 only for explicit facts.
- prohibited_claims should capture tempting claims the system must NOT make because the resume does not establish them.
- clarification_questions: maximum 7. Ask only the single most useful missing decision-critical questions: remote/work format, geography, minimum salary, fixed/variable compensation, language tolerance, hard exclusions, or work authorization when materially relevant.
- Do not ask things already explicit in the resume.
- Do not ask for adjacent_roles, missing_requirements, or any field merely because it is absent from the database.
- Unknown is a valid answer. Never convert unknown into false, no, or an invented fact.
- Questions must be concise and in Russian.

RESUME:\n{parsed_text[:MAX_AI_CHARS]}
"""
    response = client.chat.completions.create(
        model=OPENROUTER_MODEL,
        messages=[{"role": "user", "content": prompt}],
    )
    raw = response.choices[0].message.content or ""
    return _extract_json(raw)


DECISION_CRITICAL_KEYS = {
    "work_format", "remote_only", "work_geography", "minimum_income", "salary_type",
    "compensation_type", "english_tolerance", "language_tolerance", "excluded_roles",
    "work_authorization",
}


def _question_key(value: object) -> str:
    key = str(value or "").strip().lower()
    return {"remote": "work_format", "salary_min": "minimum_income", "languages": "language_tolerance"}.get(key, key)


def _has_explicit_fact(profile: dict, facts: list[dict], key: str) -> bool:
    aliases = {key}
    if key in {"work_format", "remote_only"}:
        aliases |= {"work_format", "remote_only", "remote"}
    if key in {"language_tolerance", "english_tolerance"}:
        aliases |= {"language_tolerance", "english_tolerance", "languages", "language"}
    if key in {"minimum_income", "salary_min"}:
        aliases |= {"minimum_income", "salary_min", "salary", "salary_constraints"}
    for name in aliases:
        if profile.get(name) not in (None, "", [], {}):
            return True
        if any(str(item.get("key") or "").lower() == name and item.get("value") not in (None, "", [], {}) for item in facts):
            return True
    return False


def _decision_questions(profile: dict, facts: list[dict], questions: list[dict]) -> list[dict]:
    result = []
    seen = set()
    priority = {key: index for index, key in enumerate((
        "work_format", "remote_only", "work_geography", "minimum_income", "salary_type",
        "compensation_type", "language_tolerance", "english_tolerance", "excluded_roles",
        "work_authorization",
    ))}
    ordered_questions = sorted(questions, key=lambda item: priority.get(_question_key(item.get("key")), 100))
    for question in ordered_questions:
        if not isinstance(question, dict):
            continue
        key = _question_key(question.get("key"))
        text = str(question.get("question") or "").strip()
        if key not in DECISION_CRITICAL_KEYS or not text or key in seen:
            continue
        if key in {"adjacent_roles", "missing_requirements"} or _has_explicit_fact(profile, facts, key):
            continue
        seen.add(key)
        result.append({"key": key, "question": text})
        if len(result) >= 7:
            break
    return result


def normalize_remote_only_answer(value: str) -> bool | None:
    text = str(value or "").strip().lower().replace("ё", "е")
    if not text:
        return None
    if any(term in text for term in ("гибрид", "hybrid", "офис", "office", "onsite", "очно")):
        return False
    if any(term in text for term in ("удален", "дистанцион", "remote", "fully remote", "wfh")):
        return True
    if text in {"да", "yes", "true", "1"}:
        return True
    if text in {"нет", "no", "false", "0"}:
        return False
    return None


def store_ai_profile(candidate_id: int, resume_id: int, profile: dict) -> None:
    profile_copy = dict(profile)
    facts = profile_copy.pop("verified_facts", []) or []
    questions = _decision_questions(profile_copy, facts, profile_copy.pop("clarification_questions", []) or [])
    with psycopg.connect(DATABASE_URL) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE resumes SET parsed_json=%s::jsonb WHERE id=%s",
                (json.dumps(profile, ensure_ascii=False), resume_id),
            )
            cur.execute(
                """
                UPDATE candidate_profiles
                SET profile_json=%s::jsonb,
                    full_name=COALESCE(NULLIF(%s,''), full_name),
                    updated_at=NOW()
                WHERE id=%s
                """,
                (json.dumps(profile_copy, ensure_ascii=False), profile.get("full_name") or "", candidate_id),
            )
            for fact in facts:
                key = str(fact.get("key") or "").strip()
                if not key:
                    continue
                value = fact.get("value")
                confidence = fact.get("confidence")
                try:
                    confidence = float(confidence) if confidence is not None else 0.9
                except Exception:
                    confidence = 0.9
                confidence = max(0.0, min(1.0, confidence))
                cur.execute(
                    """
                    INSERT INTO verified_facts(candidate_id,fact_key,fact_value,source,confidence)
                    VALUES (%s,%s,%s::jsonb,'resume',%s)
                    ON CONFLICT(candidate_id,fact_key)
                    DO UPDATE SET fact_value=EXCLUDED.fact_value, source='resume', confidence=EXCLUDED.confidence
                    """,
                    (candidate_id, key, json.dumps(value, ensure_ascii=False), confidence),
                )
            cur.execute("DELETE FROM onboarding_questions WHERE candidate_id=%s", (candidate_id,))
            order = 1
            seen = set()
            for order, q in enumerate(questions, start=1):
                key = str(q.get("key") or "").strip()
                text = str(q.get("question") or "").strip()
                if key and text and key not in seen:
                    seen.add(key)
                    cur.execute(
                        "INSERT INTO onboarding_questions(candidate_id,question_order,question_key,question_text,status) VALUES(%s,%s,%s,%s,%s)",
                        (candidate_id, order, key, text, "pending" if order == 1 else "deferred"),
                    )
        conn.commit()


def get_next_question(candidate_id: int):
    with psycopg.connect(DATABASE_URL) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, question_key, question_text
                FROM onboarding_questions
                WHERE candidate_id=%s AND status='pending'
                ORDER BY question_order,id LIMIT 1
                """,
                (candidate_id,),
            )
            return cur.fetchone()


def answer_current_question(candidate_id: int, answer: str) -> str | None:
    with psycopg.connect(DATABASE_URL) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, question_key FROM onboarding_questions
                WHERE candidate_id=%s AND status='pending'
                ORDER BY question_order,id LIMIT 1 FOR UPDATE
                """,
                (candidate_id,),
            )
            row = cur.fetchone()
            if not row:
                return None
            question_id, key = row
            cur.execute(
                "UPDATE onboarding_questions SET answer_text=%s,status='answered',answered_at=NOW() WHERE id=%s",
                (answer, question_id),
            )
            cur.execute(
                """
                INSERT INTO verified_facts(candidate_id,fact_key,fact_value,source,confidence)
                VALUES(%s,%s,%s::jsonb,'user',1.0)
                ON CONFLICT(candidate_id,fact_key)
                DO UPDATE SET fact_value=EXCLUDED.fact_value,source='user',confidence=1.0
                """,
                (candidate_id, key, json.dumps(answer, ensure_ascii=False)),
            )
            if key in DECISION_CRITICAL_KEYS:
                preference_update = {key: answer}
                if key in {"work_format", "remote_only"}:
                    preference_update["remote_only"] = normalize_remote_only_answer(answer)
                cur.execute(
                    """
                    UPDATE candidate_profiles
                    SET search_preferences=search_preferences || %s::jsonb, updated_at=NOW()
                    WHERE id=%s
                    """,
                    (json.dumps(preference_update, ensure_ascii=False), candidate_id),
                )
        conn.commit()
    return key


def advance_onboarding(candidate_id: int) -> None:
    """Release one useful deferred question after the previous answer."""
    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT profile_json,search_preferences FROM candidate_profiles WHERE id=%s", (candidate_id,))
        candidate_row = cur.fetchone()
        cur.execute("SELECT fact_key,fact_value FROM verified_facts WHERE candidate_id=%s", (candidate_id,))
        facts = [{"key": row[0], "value": row[1]} for row in cur.fetchall()]
        cur.execute("SELECT id,question_key,question_text FROM onboarding_questions WHERE candidate_id=%s AND status='deferred' ORDER BY question_order,id", (candidate_id,))
        deferred = [{"id": row[0], "key": row[1], "question": row[2]} for row in cur.fetchall()]
        if not candidate_row or not deferred:
            return
        profile = candidate_row[0] or {}
        preferences = candidate_row[1] or {}
        allowed = _decision_questions(profile, facts, deferred)
        if not allowed:
            cur.execute("UPDATE onboarding_questions SET status='skipped' WHERE candidate_id=%s AND status='deferred'", (candidate_id,))
            conn.commit()
            return
        chosen_key = None
        if OPENROUTER_API_KEY:
            context = {
                "roles": (profile.get("roles") or [])[:12],
                "skills": (profile.get("skills") or [])[:20],
                "preferences": preferences,
                "verified_facts": facts[:30],
                "candidates": allowed,
            }
            prompt = f"""Choose the single most useful next onboarding question. Use only verified facts and preferences. Do not invent facts. Return JSON only: {{\"question_key\": string|null}}. If no question can materially improve job search, return null.\nCONTEXT: {json.dumps(context, ensure_ascii=False)}"""
            try:
                client = OpenAI(api_key=OPENROUTER_API_KEY, base_url="https://openrouter.ai/api/v1")
                response = client.chat.completions.create(model=OPENROUTER_MODEL, messages=[{"role": "user", "content": prompt}], temperature=0.0, max_tokens=120)
                chosen_key = str(_extract_json(response.choices[0].message.content or "").get("question_key") or "").strip()
            except Exception:
                chosen_key = None
        selected = next((item for item in allowed if item["key"] == chosen_key), allowed[0])
        cur.execute("UPDATE onboarding_questions SET status='pending' WHERE question_key=%s AND candidate_id=%s AND status='deferred'", (selected["key"], candidate_id))
        conn.commit()


@dp.message(CommandStart())
async def start(message: Message):
    _, candidate_id = upsert_user(message)
    pending = get_next_question(candidate_id)
    if pending:
        await message.answer(f"Продолжаем настройку профиля.\n\n{pending[2]}")
    else:
        await message.answer(
            "Я ваш Job Agent.\n\nОтправьте актуальное резюме в PDF или DOCX. "
            "Я разберу его, создам профиль и задам только важные уточняющие вопросы."
        )


@dp.message(F.document)
async def resume_received(message: Message):
    _, candidate_id = upsert_user(message)
    document = message.document
    filename = document.file_name or "resume"
    lower = filename.lower()
    if not (lower.endswith(".pdf") or lower.endswith(".docx")):
        await message.answer("Принимаю резюме только в PDF или DOCX.")
        return
    if document.file_size and document.file_size > MAX_FILE_BYTES:
        await message.answer("Файл слишком большой. Максимальный размер — 15 МБ.")
        return
    safe_name = re.sub(r"[^\w.\- ]+", "_", filename, flags=re.UNICODE).strip() or "resume"
    user_dir = RESUME_DIR / str(candidate_id)
    user_dir.mkdir(parents=True, exist_ok=True)
    destination = user_dir / f"{document.file_unique_id}_{safe_name}"
    await message.answer("Резюме получил. Читаю файл…")
    try:
        await message.bot.download(document, destination=destination)
        if lower.endswith(".pdf"):
            parsed_text = await asyncio.to_thread(extract_pdf_text, destination)
            file_type = "pdf"
        else:
            parsed_text = await asyncio.to_thread(extract_docx_text, destination)
            file_type = "docx"
    except Exception as exc:
        print(f"Resume parse error: {exc!r}")
        await message.answer("Не смог прочитать этот файл. Попробуйте другую версию PDF/DOCX.")
        return
    if len(parsed_text) < 80:
        await message.answer("Текста почти не извлеклось. Лучше отправить DOCX или текстовый PDF.")
        return
    resume_id = save_resume(candidate_id, filename, destination, parsed_text, file_type)
    await message.answer(f"✅ Текст резюме извлечён ({len(parsed_text):,} символов). Теперь AI собирает профиль…")
    try:
        profile = await asyncio.to_thread(analyze_resume_with_ai, parsed_text)
        await asyncio.to_thread(store_ai_profile, candidate_id, resume_id, profile)
    except Exception as exc:
        error_text = f"{type(exc).__name__}: {exc}"
        print(f"AI profile error: {error_text}", flush=True)
        await message.answer(
            "❌ AI-разбор завершился ошибкой:\n\n"
            f"{error_text[:3500]}"
        )
        return
    skills = profile.get("skills") or []
    roles = profile.get("roles") or []
    await message.answer(
        "✅ Профиль создан.\n\n"
        f"Ролей найдено: {len(roles)}\nНавыков: {len(skills)}\n\n"
        "Теперь несколько вопросов. Отвечай обычным сообщением — каждый ответ сохраню как подтверждённый факт."
    )
    pending = get_next_question(candidate_id)
    if pending:
        await message.answer(pending[2])


@dp.message(F.text)
async def text_received(message: Message):
    _, candidate_id = upsert_user(message)
    pending = get_next_question(candidate_id)
    if not pending:
        await message.answer("Профиль настроен. Следующий модуль — автономный поиск и оценка вакансий.")
        return
    answer = (message.text or "").strip()
    if not answer:
        return
    answer_current_question(candidate_id, answer)
    await asyncio.to_thread(advance_onboarding, candidate_id)
    next_q = get_next_question(candidate_id)
    if next_q:
        await message.answer(f"✅ Сохранил.\n\n{next_q[2]}")
    else:
        await message.answer(
            "✅ Настройка профиля завершена.\n\n"
            "Теперь у агента есть резюме, подтверждённые факты и правила поиска. "
            "Следующий этап — подключаем источники вакансий и автоматическое APPLY / SKIP."
        )


@dp.message()
async def fallback(message: Message):
    await message.answer("Отправьте резюме PDF/DOCX или ответьте текстом на текущий вопрос.")


async def main():
    bot = Bot(BOT_TOKEN)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
