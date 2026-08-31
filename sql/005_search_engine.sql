CREATE TABLE IF NOT EXISTS search_runs (
    id BIGSERIAL PRIMARY KEY,
    candidate_id BIGINT REFERENCES candidate_profiles(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'running',
    sources JSONB NOT NULL DEFAULT '[]'::jsonb,
    fetched_count INTEGER NOT NULL DEFAULT 0,
    new_vacancies_count INTEGER NOT NULL DEFAULT 0,
    analyzed_count INTEGER NOT NULL DEFAULT 0,
    apply_count INTEGER NOT NULL DEFAULT 0,
    skip_count INTEGER NOT NULL DEFAULT 0,
    need_info_count INTEGER NOT NULL DEFAULT 0,
    error_text TEXT,
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_vacancies_found_at ON vacancies(found_at DESC);
CREATE INDEX IF NOT EXISTS idx_vacancy_matches_candidate_decision ON vacancy_matches(candidate_id, decision, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_applications_candidate_status ON applications(candidate_id, status, created_at DESC);
