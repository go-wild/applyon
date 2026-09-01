ALTER TABLE search_runs
    ADD COLUMN IF NOT EXISTS last_progress_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS last_error TEXT;

UPDATE search_runs
SET last_progress_at = COALESCE(last_progress_at, started_at, NOW()),
    last_error = COALESCE(last_error, error_text)
WHERE last_progress_at IS NULL OR last_error IS NULL;

ALTER TABLE search_runs
    ALTER COLUMN last_progress_at SET DEFAULT NOW(),
    ALTER COLUMN last_progress_at SET NOT NULL;

CREATE INDEX IF NOT EXISTS idx_search_runs_running_progress
    ON search_runs(status, last_progress_at)
    WHERE status = 'running';
