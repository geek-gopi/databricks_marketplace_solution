"""Probe statements. Table and column names come from the catalog, never from user text."""

from __future__ import annotations

from cost_guard.catalog import TableSpec
from cost_guard.sqlutil import require_column, require_system_table, tagged, validated_lookback_days


def session_sql() -> str:
    return tagged(
        "session",
        """
SELECT
    current_user() AS current_user,
    current_catalog() AS current_catalog
""",
    )


def session_user_only_sql() -> str:
    return tagged(
        "session_user_only",
        """
SELECT current_user() AS current_user
""",
    )


def inventory_tables_sql() -> str:
    return tagged(
        "inventory_tables",
        """
SELECT table_schema, table_name
FROM system.information_schema.tables
WHERE table_catalog = 'system'
  AND table_schema IN ('billing', 'compute', 'query', 'lakeflow')
""",
    )


def inventory_columns_sql() -> str:
    return tagged(
        "inventory_columns",
        """
SELECT table_schema, table_name, column_name
FROM system.information_schema.columns
WHERE table_catalog = 'system'
  AND table_schema IN ('billing', 'compute', 'query', 'lakeflow')
""",
    )


def sample_sql(table: str) -> str:
    name = require_system_table(table)
    return tagged(
        f"table_sample:{name}",
        f"""
SELECT 1 AS row_present
FROM {name}
LIMIT 1
""",
    )


def window_stats_sql(spec: TableSpec, *, lookback_days: int, time_column: str, filter_column: str) -> str:
    name = require_system_table(spec.name)
    days = validated_lookback_days(lookback_days)
    displayed = require_column(time_column)
    filtered = require_column(filter_column)
    # usage_date is a date; timestamp columns compare with a timestamp bound.
    if filtered == "usage_date":
        predicate = f"{filtered} >= current_date() - INTERVAL {days} DAYS"
    else:
        predicate = f"{filtered} >= current_timestamp() - INTERVAL {days} DAYS"
    return tagged(
        f"table_stats:{name}",
        f"""
SELECT
    COUNT(*) AS row_count,
    CAST(MIN({displayed}) AS STRING) AS min_time,
    CAST(MAX({displayed}) AS STRING) AS max_time
FROM {name}
WHERE {predicate}
""",
    )


def full_stats_sql(spec: TableSpec, *, time_column: str | None) -> str:
    name = require_system_table(spec.name)
    if time_column:
        column = require_column(time_column)
        time_sql = f"CAST(MIN({column}) AS STRING) AS min_time, CAST(MAX({column}) AS STRING) AS max_time"
    else:
        time_sql = "CAST(NULL AS STRING) AS min_time, CAST(NULL AS STRING) AS max_time"
    return tagged(
        f"table_stats:{name}",
        f"""
SELECT
    COUNT(*) AS row_count,
    {time_sql}
FROM {name}
""",
    )


def capped_stats_sql(spec: TableSpec) -> str:
    name = require_system_table(spec.name)
    return tagged(
        f"table_stats:{name}",
        f"""
SELECT
    COUNT(*) AS row_count,
    CAST(NULL AS STRING) AS min_time,
    CAST(NULL AS STRING) AS max_time
FROM (
    SELECT 1 AS present
    FROM {name}
    LIMIT 1000
) capped
""",
    )
