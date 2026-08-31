CREATE TABLE IF NOT EXISTS onboarding_questions (
    id BIGSERIAL PRIMARY KEY,
    candidate_id BIGINT NOT NULL REFERENCES candidate_profiles(id) ON DELETE CASCADE,
    question_order INTEGER NOT NULL,
    question_key TEXT NOT NULL,
    question_text TEXT NOT NULL,
    question_type TEXT NOT NULL DEFAULT 'text',
    answer_text TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    answered_at TIMESTAMPTZ,
    UNIQUE(candidate_id, question_key)
);

CREATE INDEX IF NOT EXISTS idx_onboarding_questions_candidate_status
    ON onboarding_questions(candidate_id, status, question_order);
