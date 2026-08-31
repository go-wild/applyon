CREATE TABLE IF NOT EXISTS candidate_source_settings (
    candidate_id BIGINT PRIMARY KEY REFERENCES candidate_profiles(id) ON DELETE CASCADE,
    source_mode TEXT NOT NULL DEFAULT 'AUTO' CHECK (source_mode IN ('AUTO', 'CUSTOM', 'MIXED')),
    enabled_builtin_sources JSONB NOT NULL DEFAULT '["remotive", "arbeitnow"]'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS custom_sources (
    id BIGSERIAL PRIMARY KEY,
    candidate_id BIGINT NOT NULL REFERENCES candidate_profiles(id) ON DELETE CASCADE,
    url TEXT NOT NULL,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    status TEXT NOT NULL DEFAULT 'NEEDS_ADAPTER' CHECK (status IN ('ACTIVE', 'UNSUPPORTED', 'NEEDS_ADAPTER', 'ERROR')),
    detected_type TEXT,
    last_error TEXT,
    last_checked_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(candidate_id, url)
);

CREATE INDEX IF NOT EXISTS idx_custom_sources_candidate ON custom_sources(candidate_id, enabled);
