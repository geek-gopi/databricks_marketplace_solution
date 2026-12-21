"""Run the workspace coverage probe one statement at a time.

Each failed statement is recorded and the probe continues. A failure never
becomes a row count of zero.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from cost_guard import statuses
from cost_guard.billing.sql import product_usage_sql, record_type_sql, unpriced_sql
from cost_guard.catalog import TABLES, TableSpec
from cost_guard.coverage.assess import assess_workloads, evidence_rows
from cost_guard.coverage.sql import (
    capped_stats_sql,
    full_stats_sql,
    inventory_columns_sql,
    inventory_tables_sql,
    sample_sql,
    session_sql,
    session_user_only_sql,
    window_stats_sql,
)
from cost_guard.models import CoverageReport, ProbeFacts, ProductUsage, TableFact, UnpricedSku
from cost_guard.sqlutil import (
    SqlExecutor,
    classify_sql_error,
    short_error,
    validated_lookback_days,
)


def run_coverage(
    executor: SqlExecutor,
    *,
    lookback_days: int = 30,
    clock: Callable[[], datetime] | None = None,
) -> CoverageReport:
    days = validated_lookback_days(lookback_days)
    generated_at = (clock or (lambda: datetime.now(timezone.utc)))()
    facts = collect_facts(executor, lookback_days=days)
    rows = [*assess_workloads(facts), *evidence_rows(facts)]
    return CoverageReport(lookback_days=days, generated_at=generated_at.isoformat(), rows=rows)


def collect_facts(executor: SqlExecutor, *, lookback_days: int) -> ProbeFacts:
    days = validated_lookback_days(lookback_days)
    session_status, session_detail = _session(executor)
    inventory_status, inventory_detail, inventory, columns = _inventory(executor)
    tables = {
        spec.name: _probe_table(
            executor,
            spec,
            lookback_days=days,
            inventory=inventory,
            columns=columns,
        )
        for spec in TABLES
    }
    usage = tables["system.billing.usage"]
    products, products_status, products_detail, identifier_status, serverless_status = _products(
        executor, days, usage
    )
    unpriced, unpriced_status, unpriced_detail = _unpriced(executor, days, usage)
    record_types, record_types_status = _record_types(executor, days, usage)
    return ProbeFacts(
        lookback_days=days,
        session_status=session_status,
        session_detail=session_detail,
        inventory_status=inventory_status,
        inventory_detail=inventory_detail,
        tables=tables,
        products_status=products_status,
        products=products,
        products_detail=products_detail,
        identifier_status=identifier_status,
        serverless_status=serverless_status,
        unpriced_status=unpriced_status,
        unpriced=unpriced,
        unpriced_detail=unpriced_detail,
        record_types_status=record_types_status,
        record_types=record_types,
    )


def _session(executor: SqlExecutor) -> tuple[str, str]:
    try:
        rows = executor.query(session_sql())
    except Exception as exc:
        # Any failure falls back the same way: retry with the user-only
        # probe, which reports the original error when that also fails.
        return _session_user_only(executor, exc)
    if not rows:
        return statuses.ERROR, "The session query returned no row."
    row = rows[0]
    user = row.get("current_user") or "unknown"
    catalog = row.get("current_catalog") or "unknown"
    return statuses.OK, f"current_user={user}; current_catalog={catalog}"


def _session_user_only(executor: SqlExecutor, first_error: BaseException) -> tuple[str, str]:
    try:
        rows = executor.query(session_user_only_sql())
    except Exception as exc:
        return statuses.ERROR, short_error(exc)
    user = rows[0].get("current_user") if rows else "unknown"
    return statuses.PARTIAL, f"current_user={user}; current_catalog unavailable ({short_error(first_error)})"


def _inventory(
    executor: SqlExecutor,
) -> tuple[str, str, set[str] | None, dict[str, set[str]] | None]:
    try:
        table_rows = executor.query(inventory_tables_sql())
    except Exception as exc:
        status = classify_sql_error(exc)
        return status, short_error(exc), None, None
    names = {
        f"system.{str(row['table_schema']).lower()}.{str(row['table_name']).lower()}"
        for row in table_rows
        if row.get("table_schema") and row.get("table_name")
    }
    columns: dict[str, set[str]] | None
    try:
        column_rows = executor.query(inventory_columns_sql())
    except Exception as exc:
        detail = (
            f"Found {len(names)} system tables. Column inventory failed: {short_error(exc)}. "
            "Freshness columns are used only where a billing column was already validated."
        )
        return statuses.PARTIAL, detail, names, None
    columns = {}
    for row in column_rows:
        schema = row.get("table_schema")
        table = row.get("table_name")
        column = row.get("column_name")
        if not schema or not table or not column:
            continue
        key = f"system.{str(schema).lower()}.{str(table).lower()}"
        columns.setdefault(key, set()).add(str(column).lower())
    return statuses.OK, f"Found {len(names)} system tables and column metadata.", names, columns


def _probe_table(
    executor: SqlExecutor,
    spec: TableSpec,
    *,
    lookback_days: int,
    inventory: set[str] | None,
    columns: dict[str, set[str]] | None,
) -> TableFact:
    if inventory is not None and spec.name not in inventory:
        return TableFact(
            status=statuses.NOT_FOUND,
            sample_rows=0,
            row_count=None,
            count_capped=False,
            min_time=None,
            max_time=None,
            detail=f"{spec.name} is not listed in system.information_schema.",
        )
    try:
        sample = executor.query(sample_sql(spec.name))
    except Exception as exc:
        return TableFact(
            status=classify_sql_error(exc),
            sample_rows=0,
            row_count=None,
            count_capped=False,
            min_time=None,
            max_time=None,
            detail=short_error(exc),
        )
    if not sample:
        return TableFact(
            status=statuses.EMPTY,
            sample_rows=0,
            row_count=0,
            count_capped=False,
            min_time=None,
            max_time=None,
            detail="SELECT 1 returned no rows.",
        )
    time_column, filter_column = _time_columns(spec, columns)
    try:
        if spec.count_mode == "window" and time_column and filter_column:
            statement = window_stats_sql(
                spec,
                lookback_days=lookback_days,
                time_column=time_column,
                filter_column=filter_column,
            )
            capped = False
        elif spec.count_mode == "full":
            statement = full_stats_sql(spec, time_column=time_column)
            capped = False
        else:
            statement = capped_stats_sql(spec)
            capped = True
        stats = executor.query(statement)
    except Exception as exc:
        return TableFact(
            status=statuses.OK,
            sample_rows=1,
            row_count=None,
            count_capped=False,
            min_time=None,
            max_time=None,
            detail=f"Readable, but the count query failed: {short_error(exc)}",
        )
    row = stats[0] if stats else {}
    raw_count = row.get("row_count")
    row_count = None if raw_count is None else int(raw_count)
    min_time = None if row.get("min_time") is None else str(row.get("min_time"))
    max_time = None if row.get("max_time") is None else str(row.get("max_time"))
    if capped:
        return TableFact(
            status=statuses.OK,
            sample_rows=1,
            row_count=row_count,
            count_capped=True,
            min_time=min_time,
            max_time=max_time,
            detail="Readable. The row count is capped at 1000. Freshness was measured only when a time column was validated.",
        )
    if spec.count_mode == "window" and row_count == 0:
        return TableFact(
            status=statuses.OUTSIDE_LOOKBACK,
            sample_rows=1,
            row_count=0,
            count_capped=False,
            min_time=min_time,
            max_time=max_time,
            detail=f"Rows exist, and none fall inside the {lookback_days}-day lookback.",
        )
    return TableFact(
        status=statuses.OK,
        sample_rows=1,
        row_count=row_count,
        count_capped=False,
        min_time=min_time,
        max_time=max_time,
        detail="Readable.",
    )


def _time_columns(spec: TableSpec, columns: dict[str, set[str]] | None) -> tuple[str | None, str | None]:
    known = None if columns is None else columns.get(spec.name)
    if known is None:
        return spec.validated_time_column, spec.validated_filter_column or spec.validated_time_column
    time_column = next((candidate for candidate in spec.time_candidates if candidate in known), None)
    if spec.validated_filter_column and spec.validated_filter_column in known:
        filter_column = spec.validated_filter_column
    else:
        filter_column = time_column
    return time_column, filter_column


def _products(
    executor: SqlExecutor,
    lookback_days: int,
    usage: TableFact,
) -> tuple[list[ProductUsage] | None, str, str, str, str]:
    if usage.status == statuses.EMPTY:
        return [], statuses.EMPTY, "Billing usage returned no rows.", statuses.OK, statuses.NOT_EVALUATED
    if usage.status != statuses.OK:
        return None, statuses.SKIPPED, usage.detail, statuses.NOT_EVALUATED, statuses.NOT_EVALUATED
    attempts = (
        {"identifiers": True, "serverless": True},
        {"identifiers": True, "serverless": False},
        {"identifiers": False, "serverless": False},
    )
    last_error = "The billing product aggregate failed."
    for attempt in attempts:
        try:
            rows = executor.query(product_usage_sql(lookback_days, **attempt))
            parsed = _parse_products(
                rows, identifiers=attempt["identifiers"], serverless=attempt["serverless"]
            )
        except Exception as exc:
            last_error = short_error(exc)
            if classify_sql_error(exc) != statuses.FIELD_MISSING:
                return None, statuses.FAILED, last_error, statuses.NOT_EVALUATED, statuses.NOT_EVALUATED
            continue
        return (
            parsed,
            statuses.OK,
            "",
            statuses.OK if attempt["identifiers"] else statuses.NOT_EVALUATED,
            statuses.OK if attempt["serverless"] else statuses.NOT_EVALUATED,
        )
    return None, statuses.FAILED, last_error, statuses.NOT_EVALUATED, statuses.NOT_EVALUATED


def _parse_products(rows: list[dict[str, Any]], *, identifiers: bool, serverless: bool) -> list[ProductUsage]:
    parsed: list[ProductUsage] = []
    for row in rows:
        parsed.append(
            ProductUsage(
                billing_origin_product=str(row.get("billing_origin_product") or "UNKNOWN"),
                records=int(row["records"]),
                usage_quantity="" if row.get("usage_quantity") is None else str(row.get("usage_quantity")),
                records_with_cluster_id=_required_int(row, "records_with_cluster_id") if identifiers else None,
                records_with_warehouse_id=_required_int(row, "records_with_warehouse_id") if identifiers else None,
                records_with_job_id=_required_int(row, "records_with_job_id") if identifiers else None,
                records_with_job_run_id=_required_int(row, "records_with_job_run_id") if identifiers else None,
                records_with_notebook_id=_required_int(row, "records_with_notebook_id") if identifiers else None,
                records_with_pipeline_id=_required_int(row, "records_with_pipeline_id") if identifiers else None,
                serverless_records=_required_int(row, "serverless_records") if serverless else None,
                min_usage_date=None if row.get("min_usage_date") is None else str(row.get("min_usage_date")),
                max_usage_date=None if row.get("max_usage_date") is None else str(row.get("max_usage_date")),
            )
        )
    return parsed


def _required_int(row: dict[str, Any], key: str) -> int:
    if key not in row or row[key] is None:
        raise KeyError(key)
    return int(row[key])


def _unpriced(
    executor: SqlExecutor, lookback_days: int, usage: TableFact
) -> tuple[list[UnpricedSku] | None, str, str]:
    if usage.status != statuses.OK:
        return None, statuses.SKIPPED, usage.detail
    try:
        rows = executor.query(unpriced_sql(lookback_days))
    except Exception as exc:
        return None, statuses.FAILED, short_error(exc)
    return (
        [
            UnpricedSku(
                sku_name=str(row.get("sku_name") or "UNKNOWN"),
                usage_unit=str(row.get("usage_unit") or "UNKNOWN"),
                records=int(row["records"]),
                usage_quantity="" if row.get("usage_quantity") is None else str(row.get("usage_quantity")),
            )
            for row in rows
        ],
        statuses.OK,
        "",
    )


def _record_types(
    executor: SqlExecutor, lookback_days: int, usage: TableFact
) -> tuple[list[tuple[str, int]] | None, str]:
    if usage.status != statuses.OK:
        return None, statuses.SKIPPED
    try:
        rows = executor.query(record_type_sql(lookback_days))
    except Exception as exc:
        return None, classify_sql_error(exc)
    return [(str(row.get("record_type") or "UNKNOWN"), int(row["records"])) for row in rows], statuses.OK
