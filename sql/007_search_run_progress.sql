ALTER TABLE search_runs
    ADD COLUMN IF NOT EXISTS show_count INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS error_count INTEGER NOT NULL DEFAULT 0;

CREATE UNIQUE INDEX IF NOT EXISTS search_runs_one_running_per_candidate
    ON search_runs(candidate_id)
    WHERE status = 'running';
