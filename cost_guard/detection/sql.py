"""Detection rule SQL.

Every query is tagged so the scripted test executor can route by check id.
Each rule reads only tables the coverage probe confirmed. A failed read
becomes a not_evaluated finding. It is never folded into a zero impact.
"""

from __future__ import annotations

from cost_guard.billing.sql import priced_usage_ctes, unpriced_sql
from cost_guard.sqlutil import tagged, validated_lookback_days


def job_run_stats_sql(lookback_days: int) -> str:
    days = validated_lookback_days(lookback_days)
    body = f"""
SELECT
    CAST(job_id AS STRING) AS job_id,
    COUNT(*) AS runs,
    SUM(CASE WHEN result_state IN ('FAILED', 'TIMEDOUT', 'ERROR', 'INTERNAL_ERROR') THEN 1 ELSE 0 END) AS failed_runs,
    CAST(AVG(run_duration_seconds) AS STRING) AS avg_duration_seconds,
    CAST(MAX(run_duration_seconds) AS STRING) AS max_duration_seconds
FROM system.lakeflow.job_run_timeline
WHERE period_end_time >= current_timestamp() - INTERVAL {days} DAYS
GROUP BY job_id
ORDER BY failed_runs DESC, runs DESC
"""
    return tagged("detection_job_run_stats", body)


def expensive_queries_sql(lookback_days: int) -> str:
    days = validated_lookback_days(lookback_days)
    body = f"""
SELECT
    CAST(statement_id AS STRING) AS statement_id,
    COALESCE(executed_by, 'unknown') AS executed_by,
    CAST(start_time AS STRING) AS start_time,
    execution_duration_ms,
    read_bytes,
    COALESCE(execution_status, 'UNKNOWN') AS execution_status,
    REGEXP_REPLACE(SUBSTR(COALESCE(statement_text, ''), 1, 120), '[\\n\\r\\t]+', ' ') AS statement_preview
FROM system.query.history
WHERE start_time >= current_timestamp() - INTERVAL {days} DAYS
ORDER BY execution_duration_ms DESC NULLS LAST
LIMIT 50
"""
    return tagged("detection_expensive_queries", body)


def interactive_daily_sql(lookback_days: int) -> str:
    days = validated_lookback_days(lookback_days)
    body = f"""
{priced_usage_ctes(days)}
SELECT
    CAST(usage_date AS STRING) AS usage_date,
    CAST(SUM(usage_quantity) AS STRING) AS total_usage,
    CAST(SUM(CASE WHEN effective_list_price IS NULL THEN 0 ELSE usage_quantity * effective_list_price END) AS STRING) AS estimated_priced_cost
FROM priced
WHERE price_rank = 1
  AND billing_origin_product = 'INTERACTIVE'
GROUP BY usage_date
ORDER BY usage_date
"""
    return tagged("detection_interactive_daily", body)


def untagged_usage_sql(lookback_days: int) -> str:
    days = validated_lookback_days(lookback_days)
    body = f"""
SELECT
    COALESCE(usage_metadata.notebook_id, '') AS notebook_id,
    COUNT(*) AS records,
    CAST(SUM(usage_quantity) AS STRING) AS usage_quantity
FROM system.billing.usage
WHERE usage_date >= current_date() - INTERVAL {days} DAYS
  AND billing_origin_product = 'INTERACTIVE'
  AND size(custom_tags) = 0
GROUP BY 1
ORDER BY records DESC
"""
    return tagged("detection_untagged_usage", body)


def classic_clusters_sql() -> str:
    body = """
SELECT 1 AS row_present
FROM system.compute.clusters
LIMIT 1
"""
    return tagged("detection_classic_clusters", body)


def warehouses_sql() -> str:
    body = """
SELECT 1 AS row_present
FROM system.compute.warehouses
LIMIT 1
"""
    return tagged("detection_warehouses", body)


def warehouse_events_sql() -> str:
    body = """
SELECT 1 AS row_present
FROM system.compute.warehouse_events
LIMIT 1
"""
    return tagged("detection_warehouse_events", body)


def rule_statements(lookback_days: int) -> list[tuple[str, str]]:
    """Every detection query, in the order the engine runs them."""
    return [
        ("detection_job_run_stats", job_run_stats_sql(lookback_days)),
        ("detection_expensive_queries", expensive_queries_sql(lookback_days)),
        ("detection_interactive_daily", interactive_daily_sql(lookback_days)),
        ("unpriced_skus", unpriced_sql(lookback_days)),
        ("detection_untagged_usage", untagged_usage_sql(lookback_days)),
        ("detection_classic_clusters", classic_clusters_sql()),
        ("detection_warehouses", warehouses_sql()),
        ("detection_warehouse_events", warehouse_events_sql()),
    ]
