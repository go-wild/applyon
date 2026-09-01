ALTER TABLE search_runs
    ADD COLUMN IF NOT EXISTS planner_calls INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS followup_calls INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS vacancy_ai_calls INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS total_llm_calls INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS input_tokens BIGINT NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS output_tokens BIGINT NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS total_tokens BIGINT NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS estimated_cost_usd NUMERIC(18, 8) NOT NULL DEFAULT 0;

CREATE TABLE IF NOT EXISTS llm_usage_events (
    id BIGSERIAL PRIMARY KEY,
    run_id BIGINT REFERENCES search_runs(id) ON DELETE CASCADE,
    candidate_id BIGINT REFERENCES candidate_profiles(id) ON DELETE CASCADE,
    call_type TEXT NOT NULL,
    model TEXT NOT NULL,
    prompt_tokens BIGINT,
    completion_tokens BIGINT,
    total_tokens BIGINT,
    latency_ms INTEGER NOT NULL,
    outcome TEXT NOT NULL,
    retry_number INTEGER NOT NULL DEFAULT 0,
    vacancy_id BIGINT REFERENCES vacancies(id) ON DELETE SET NULL,
    source TEXT,
    query TEXT,
    estimated_cost_usd NUMERIC(18, 8) NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_llm_usage_events_run ON llm_usage_events(run_id, created_at);
CREATE INDEX IF NOT EXISTS idx_llm_usage_events_candidate ON llm_usage_events(candidate_id, created_at);
