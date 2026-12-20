-- Run this in the SQL editor attached to a serverless SQL warehouse.
-- Running it from a notebook on serverless compute does not create warehouse telemetry.
-- Re-run notebooks/01_workspace_coverage after billing ingestion.
SELECT
    current_timestamp() AS probe_ran_at,
    current_user() AS probe_user,
    current_catalog() AS probe_catalog;
