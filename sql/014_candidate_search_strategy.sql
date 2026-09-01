CREATE TABLE IF NOT EXISTS candidate_search_strategies (
    candidate_id BIGINT PRIMARY KEY REFERENCES candidate_profiles(id) ON DELETE CASCADE,
    strategy_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    profile_updated_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
