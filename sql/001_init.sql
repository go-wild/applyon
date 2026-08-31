CREATE TABLE IF NOT EXISTS candidate_profiles (
    id BIGSERIAL PRIMARY KEY,
    telegram_user_id BIGINT,
    full_name TEXT,
    profile_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    search_preferences JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS resumes (
    id BIGSERIAL PRIMARY KEY,
    candidate_id BIGINT REFERENCES candidate_profiles(id) ON DELETE CASCADE,
    original_filename TEXT NOT NULL,
    storage_path TEXT,
    parsed_text TEXT,
    parsed_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    is_primary BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS verified_facts (
    id BIGSERIAL PRIMARY KEY,
    candidate_id BIGINT REFERENCES candidate_profiles(id) ON DELETE CASCADE,
    fact_key TEXT NOT NULL,
    fact_value JSONB NOT NULL,
    source TEXT NOT NULL,
    confidence NUMERIC(4,3),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(candidate_id, fact_key)
);

CREATE TABLE IF NOT EXISTS vacancies (
    id BIGSERIAL PRIMARY KEY,
    source TEXT NOT NULL,
    external_id TEXT,
    source_url TEXT,
    title TEXT NOT NULL,
    company TEXT,
    location TEXT,
    salary_text TEXT,
    description TEXT NOT NULL,
    raw_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    fingerprint TEXT,
    published_at TIMESTAMPTZ,
    found_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(source, external_id)
);

CREATE TABLE IF NOT EXISTS vacancy_matches (
    id BIGSERIAL PRIMARY KEY,
    candidate_id BIGINT REFERENCES candidate_profiles(id) ON DELETE CASCADE,
    vacancy_id BIGINT REFERENCES vacancies(id) ON DELETE CASCADE,
    match_score INTEGER,
    decision TEXT NOT NULL,
    reasons JSONB NOT NULL DEFAULT '[]'::jsonb,
    missing_requirements JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(candidate_id, vacancy_id)
);

CREATE TABLE IF NOT EXISTS applications (
    id BIGSERIAL PRIMARY KEY,
    candidate_id BIGINT REFERENCES candidate_profiles(id) ON DELETE CASCADE,
    vacancy_id BIGINT REFERENCES vacancies(id) ON DELETE CASCADE,
    status TEXT NOT NULL,
    adapted_resume_path TEXT,
    cover_letter TEXT,
    answers_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    applied_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
