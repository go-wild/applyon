ALTER TABLE candidate_source_settings
    ALTER COLUMN enabled_builtin_sources SET DEFAULT '["remotive", "arbeitnow", "remoteok", "himalayas", "working_nomads", "we_work_remotely", "jobspresso"]'::jsonb;

UPDATE candidate_source_settings
SET enabled_builtin_sources = (
    SELECT jsonb_agg(DISTINCT item.source_name ORDER BY item.source_name)
    FROM jsonb_array_elements_text(enabled_builtin_sources || '["remoteok", "himalayas", "working_nomads", "we_work_remotely", "jobspresso"]'::jsonb) AS item(source_name)
)
WHERE source_mode = 'AUTO';
