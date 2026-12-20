"""System tables the POC may use. Presence is probed; it is not assumed."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TableSpec:
    name: str
    workload: str
    purpose: str
    required: bool
    count_mode: str  # window, full, capped
    # Candidates are checked against information_schema before use.
    time_candidates: tuple[str, ...] = ()
    # Used only when information_schema is unavailable and the column was
    # confirmed in a real workspace DESCRIBE (billing tables only).
    validated_time_column: str | None = None
    validated_filter_column: str | None = None


TABLES: tuple[TableSpec, ...] = (
    TableSpec(
        name="system.billing.usage",
        workload="billing",
        purpose="Usage quantities, SKUs, and workload identifiers.",
        required=True,
        count_mode="window",
        time_candidates=("usage_end_time", "usage_date"),
        validated_time_column="usage_end_time",
        validated_filter_column="usage_date",
    ),
    TableSpec(
        name="system.billing.list_prices",
        workload="pricing",
        purpose="List price used for indicative cost. Not an invoice.",
        required=True,
        count_mode="full",
        time_candidates=("price_start_time",),
        validated_time_column="price_start_time",
    ),
    TableSpec(
        name="system.billing.account_prices",
        workload="pricing",
        purpose="Optional contracted prices. The POC still labels list-price estimates.",
        required=False,
        count_mode="capped",
    ),
    TableSpec(
        name="system.compute.clusters",
        workload="classic_interactive_cluster",
        purpose="Classic interactive cluster inventory. Required before any idle termination test.",
        required=True,
        count_mode="capped",
        time_candidates=("change_time", "create_time"),
    ),
    TableSpec(
        name="system.compute.warehouses",
        workload="sql_warehouse",
        purpose="SQL warehouse inventory.",
        required=True,
        count_mode="capped",
        time_candidates=("change_time", "create_time"),
    ),
    TableSpec(
        name="system.compute.warehouse_events",
        workload="sql_warehouse",
        purpose="Warehouse start/stop events used for idle windows.",
        required=True,
        count_mode="capped",
        time_candidates=("event_time", "event_start_time"),
    ),
    TableSpec(
        name="system.query.history",
        workload="sql_warehouse",
        purpose="SQL statement history for duration and scan evidence.",
        required=True,
        count_mode="capped",
        time_candidates=("start_time", "end_time"),
    ),
    TableSpec(
        name="system.lakeflow.job_run_timeline",
        workload="jobs",
        purpose="Job run intervals for retries, duration, and failure checks.",
        required=True,
        count_mode="capped",
        time_candidates=("period_start_time", "period_end_time"),
    ),
    TableSpec(
        name="system.lakeflow.job_task_run_timeline",
        workload="jobs",
        purpose="Task run intervals for comparable job baselines.",
        required=True,
        count_mode="capped",
        time_candidates=("period_start_time", "period_end_time"),
    ),
    TableSpec(
        name="system.lakeflow.pipeline_update_timeline",
        workload="lakeflow_pipelines",
        purpose="Pipeline update history for mode and throughput observations.",
        required=True,
        count_mode="capped",
        time_candidates=("period_start_time", "period_end_time"),
    ),
)

TABLES_BY_NAME: dict[str, TableSpec] = {spec.name: spec for spec in TABLES}

CHARTER_WORKLOADS: tuple[str, ...] = (
    "billing",
    "pricing",
    "interactive_serverless",
    "classic_interactive_cluster",
    "notebooks",
    "jobs",
    "sql_warehouse",
    "lakeflow_pipelines",
)
