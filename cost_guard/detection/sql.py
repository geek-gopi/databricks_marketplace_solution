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
WITH run_slices AS (
    SELECT
        CAST(job_id AS STRING) AS job_id,
        CAST(run_id AS STRING) AS run_id,
        result_state,
        run_duration_seconds,
        period_end_time
    FROM system.lakeflow.job_run_timeline
    WHERE period_end_time >= current_timestamp() - INTERVAL {days} DAYS
),
run_terminal AS (
    -- The timeline emits one row per period slice and result_state is only
    -- set on the slice that ends the run. Keep one row per run so a long
    -- run is not counted once per slice.
    SELECT
        job_id,
        run_id,
        result_state,
        run_duration_seconds
    FROM run_slices
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY job_id, run_id
        ORDER BY CASE WHEN result_state IS NOT NULL THEN 0 ELSE 1 END, period_end_time DESC
    ) = 1
)
SELECT
    job_id,
    COUNT(DISTINCT run_id) AS runs,
    -- Documented result_state values are SUCCEEDED, FAILED, SKIPPED,
    -- CANCELLED, TIMED_OUT, ERROR, BLOCKED (or NULL). Only the
    -- unsuccessful terminal states count as failed runs.
    SUM(CASE WHEN result_state IN ('FAILED', 'TIMED_OUT', 'ERROR') THEN 1 ELSE 0 END) AS failed_runs,
    CAST(AVG(run_duration_seconds) AS STRING) AS avg_duration_seconds,
    CAST(MAX(run_duration_seconds) AS STRING) AS max_duration_seconds
FROM run_terminal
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


_BILLING_PRODUCTS = frozenset({"INTERACTIVE", "JOBS", "PIPELINE"})


def product_daily_sql(product: str, lookback_days: int, check_id: str) -> str:
    """Daily priced usage and estimated cost for one billing product."""
    if product not in _BILLING_PRODUCTS:
        raise ValueError(f"Unknown billing product: {product}")
    days = validated_lookback_days(lookback_days)
    body = f"""
{priced_usage_ctes(days)}
SELECT
    CAST(usage_date AS STRING) AS usage_date,
    CAST(SUM(usage_quantity) AS STRING) AS total_usage,
    CAST(SUM(CASE WHEN effective_list_price IS NULL THEN 0 ELSE usage_quantity * effective_list_price END) AS STRING) AS estimated_priced_cost
FROM priced
WHERE price_rank = 1
  AND billing_origin_product = '{product}'
GROUP BY usage_date
ORDER BY usage_date
"""
    return tagged(check_id, body)


def interactive_daily_sql(lookback_days: int) -> str:
    return product_daily_sql("INTERACTIVE", lookback_days, "detection_interactive_daily")


def job_daily_sql(lookback_days: int) -> str:
    return product_daily_sql("JOBS", lookback_days, "detection_job_daily")


def pipeline_daily_sql(lookback_days: int) -> str:
    return product_daily_sql("PIPELINE", lookback_days, "detection_pipeline_daily")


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
WHERE delete_time IS NULL
LIMIT 1
"""
    return tagged("detection_classic_clusters", body)


def warehouses_sql() -> str:
    body = """
SELECT 1 AS row_present
FROM system.compute.warehouses
WHERE delete_time IS NULL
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


def cluster_auto_termination_sql() -> str:
    body = """
WITH live_cluster_config AS (
    -- The clusters table is a slow-changing dimension: one row per config
    -- change, deleted clusters included. Keep only live clusters and their
    -- latest configuration so deleted clusters and old settings are not flagged.
    SELECT
        CAST(cluster_id AS STRING) AS cluster_id,
        COALESCE(cluster_name, '') AS cluster_name,
        auto_termination_minutes
    FROM system.compute.clusters
    WHERE delete_time IS NULL
    QUALIFY ROW_NUMBER() OVER (PARTITION BY cluster_id ORDER BY create_time DESC) = 1
)
SELECT
    cluster_id,
    cluster_name,
    auto_termination_minutes
FROM live_cluster_config
WHERE auto_termination_minutes IS NULL OR auto_termination_minutes <= 0
ORDER BY cluster_id
"""
    return tagged("detection_cluster_auto_termination", body)


def warehouse_auto_stop_sql() -> str:
    body = """
WITH live_warehouse_config AS (
    -- The warehouses table is a snapshot per configuration change, deleted
    -- warehouses included. Keep only live warehouses and their latest settings.
    SELECT
        CAST(warehouse_id AS STRING) AS warehouse_id,
        COALESCE(warehouse_name, '') AS warehouse_name,
        auto_stop_minutes
    FROM system.compute.warehouses
    WHERE delete_time IS NULL
    QUALIFY ROW_NUMBER() OVER (PARTITION BY warehouse_id ORDER BY change_time DESC) = 1
)
SELECT
    warehouse_id,
    warehouse_name,
    auto_stop_minutes
FROM live_warehouse_config
WHERE auto_stop_minutes IS NULL OR auto_stop_minutes <= 0
ORDER BY warehouse_id
"""
    return tagged("detection_warehouse_auto_stop", body)


def scan_heavy_queries_sql(lookback_days: int) -> str:
    days = validated_lookback_days(lookback_days)
    body = f"""
SELECT
    CAST(statement_id AS STRING) AS statement_id,
    COALESCE(executed_by, 'unknown') AS executed_by,
    read_bytes,
    read_rows,
    produced_rows,
    SUBSTR(COALESCE(statement_text, ''), 1, 120) AS statement_preview
FROM system.query.history
WHERE start_time >= current_timestamp() - INTERVAL {days} DAYS
  AND read_bytes IS NOT NULL
  AND read_rows IS NOT NULL
  AND produced_rows IS NOT NULL
ORDER BY read_bytes DESC
LIMIT 50
"""
    return tagged("detection_scan_heavy", body)


def rule_statements(lookback_days: int) -> list[tuple[str, str]]:
    """Every detection query, in the order the engine runs them."""
    return [
        ("detection_job_run_stats", job_run_stats_sql(lookback_days)),
        ("detection_expensive_queries", expensive_queries_sql(lookback_days)),
        ("detection_scan_heavy", scan_heavy_queries_sql(lookback_days)),
        ("detection_interactive_daily", interactive_daily_sql(lookback_days)),
        ("detection_job_daily", job_daily_sql(lookback_days)),
        ("detection_pipeline_daily", pipeline_daily_sql(lookback_days)),
        ("unpriced_skus", unpriced_sql(lookback_days)),
        ("detection_untagged_usage", untagged_usage_sql(lookback_days)),
        ("detection_classic_clusters", classic_clusters_sql()),
        ("detection_cluster_auto_termination", cluster_auto_termination_sql()),
        ("detection_warehouses", warehouses_sql()),
        ("detection_warehouse_events", warehouse_events_sql()),
        ("detection_warehouse_auto_stop", warehouse_auto_stop_sql()),
    ]
