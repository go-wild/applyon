ALTER TABLE vacancy_matches
    ADD COLUMN IF NOT EXISTS user_decision TEXT,
    ADD COLUMN IF NOT EXISTS favorite BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS user_decided_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS hard_failures JSONB NOT NULL DEFAULT '[]'::jsonb;

CREATE INDEX IF NOT EXISTS idx_vacancy_matches_candidate_favorite
    ON vacancy_matches(candidate_id, favorite, created_at DESC);
