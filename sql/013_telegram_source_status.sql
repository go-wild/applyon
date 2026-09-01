ALTER TABLE custom_sources
    DROP CONSTRAINT IF EXISTS custom_sources_status_check;

ALTER TABLE custom_sources
    ADD CONSTRAINT custom_sources_status_check
    CHECK (status IN ('ACTIVE', 'UNSUPPORTED', 'NEEDS_ADAPTER', 'ERROR', 'BLOCKED'));
