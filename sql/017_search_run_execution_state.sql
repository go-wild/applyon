ALTER TABLE search_runs
    ADD COLUMN IF NOT EXISTS current_step TEXT,
    ADD COLUMN IF NOT EXISTS current_source TEXT,
    ADD COLUMN IF NOT EXISTS current_query TEXT;
