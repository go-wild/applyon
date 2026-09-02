ALTER TABLE search_runs
    ADD COLUMN IF NOT EXISTS search_request JSONB NOT NULL DEFAULT '{}'::jsonb;
