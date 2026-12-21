"""Run the detection rules and turn telemetry rows into findings.

A rule only fires on evidence. A failed read, an empty source, or a
sample below the minimum produces not_evaluated / not_fired /
insufficient_data. None of those outcomes is an impact of zero.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from statistics import median
from typing import Any, Protocol

from cost_guard.billing.sql import unpriced_sql
from cost_guard.detection.models import (
    FIRED,
    INSUFFICIENT_DATA,
    NOT_EVALUATED,
    NOT_FIRED,
    DetectionReport,
    Finding,
)
from cost_guard.detection.sql import (
    classic_clusters_sql,
    cluster_auto_termination_sql,
    expensive_queries_sql,
    interactive_daily_sql,
    job_daily_sql,
    job_run_stats_sql,
    pipeline_daily_sql,
    scan_heavy_queries_sql,
    untagged_usage_sql,
    warehouse_auto_stop_sql,
    warehouse_events_sql,
    warehouses_sql,
)
from cost_guard.sqlutil import short_error, validated_lookback_days


class SqlExecutor(Protocol):
    def query(self, statement: str) -> list[dict[str, Any]]:
        """Run a SELECT and return rows as dictionaries."""


@dataclass(frozen=True)
class Thresholds:
    expensive_query_ms: int = 600_000
    expensive_read_bytes: int = 1_073_741_824
    spike_factor: float = 3.0
    spike_min_usage: float = 1.0
    job_retry_runs: int = 5
    job_min_samples: int = 5
    job_duration_factor: float = 3.0
    scan_min_read_bytes: int = 1_073_741_824
    scan_output_ratio: float = 1000.0
    job_spike_min_usage: float = 0.05
    pipeline_spike_min_usage: float = 0.05


def run_detection(
    executor: SqlExecutor,
    *,
    lookback_days: int = 30,
    thresholds: Thresholds | None = None,
    clock: Callable[[], datetime] | None = None,
) -> DetectionReport:
    days = validated_lookback_days(lookback_days)
    rules = thresholds or Thresholds()
    generated_at = (clock or (lambda: datetime.now(timezone.utc)))()
    findings: list[Finding] = []
    findings.extend(_job_rules(executor, days, rules))
    findings.extend(_expensive_query_rule(executor, days, rules))
    findings.extend(_scan_heavy_rule(executor, days, rules))
    findings.extend(_interactive_spike_rule(executor, days, rules))
    findings.extend(_job_dbu_spike_rule(executor, days, rules))
    findings.extend(_pipeline_spike_rule(executor, days, rules))
    findings.extend(_unpriced_rule(executor, days))
    findings.extend(_untagged_rule(executor, days))
    findings.extend(_classic_cluster_rule(executor))
    findings.extend(_cluster_auto_termination_rule(executor))
    findings.extend(_warehouse_idle_rule(executor))
    findings.extend(_warehouse_auto_stop_rule(executor))
    return DetectionReport(lookback_days=days, generated_at=generated_at.isoformat(), findings=findings)


def _int_or_none(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _float_or_none(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _finding(
    *,
    rule_id: str,
    workload: str,
    status: str,
    severity: str,
    evidence: str = "",
    estimated_impact: str = "",
    recommended_action: str = "",
    detail: str = "",
    next_step: str = "",
    resource: str = "",
) -> Finding:
    return Finding(
        rule_id=rule_id,
        workload=workload,
        resource=resource,
        status=status,
        severity=severity,
        evidence=evidence,
        estimated_impact=estimated_impact,
        recommended_action=recommended_action,
        detail=detail,
        next_step=next_step,
    )


def _not_evaluated(rule_id: str, workload: str, exc: BaseException) -> Finding:
    return _finding(
        rule_id=rule_id,
        workload=workload,
        status=NOT_EVALUATED,
        severity="unknown",
        estimated_impact="unknown",
        detail=short_error(exc),
        next_step="Fix the source read, then re-run detection. This failure is not an impact of zero.",
    )


def _job_rules(executor: SqlExecutor, days: int, rules: Thresholds) -> list[Finding]:
    try:
        rows = executor.query(job_run_stats_sql(days))
    except Exception as exc:
        return [
            _not_evaluated(rule, "jobs", exc)
            for rule in ("job_failed_runs", "job_retry_pattern", "job_duration_outlier")
        ]
    findings: list[Finding] = []
    fired_failed = False
    fired_retry = False
    fired_outlier = False
    below_samples = False
    for row in rows:
        job_id = str(row.get("job_id") or "unknown")
        runs = _int_or_none(row.get("runs"))
        failed = _int_or_none(row.get("failed_runs"))
        avg = _float_or_none(row.get("avg_duration_seconds"))
        peak = _float_or_none(row.get("max_duration_seconds"))
        if runs is None or failed is None:
            findings.append(
                _finding(
                    rule_id="job_failed_runs",
                    workload="jobs",
                    resource=job_id,
                    status=INSUFFICIENT_DATA,
                    severity="unknown",
                    estimated_impact="unknown",
                    detail="Run counts could not be read from the timeline row.",
                    next_step="Re-run the probe. Missing counts are not zero failures.",
                )
            )
            continue
        if failed > 0:
            fired_failed = True
            findings.append(
                _finding(
                    rule_id="job_failed_runs",
                    workload="jobs",
                    resource=job_id,
                    status=FIRED,
                    severity="medium",
                    evidence=f"failed_runs={failed} of runs={runs} in the lookback",
                    estimated_impact="not estimated; failed runs can still bill DBUs",
                    recommended_action=(
                        "Investigate the run's termination_code in system.lakeflow.job_run_timeline before retrying."
                    ),
                    detail="The job run timeline records failed or timed-out runs in the lookback.",
                )
            )
        if runs >= rules.job_retry_runs:
            fired_retry = True
            findings.append(
                _finding(
                    rule_id="job_retry_pattern",
                    workload="jobs",
                    resource=job_id,
                    status=FIRED,
                    severity="medium",
                    evidence=f"runs={runs} in the lookback, threshold={rules.job_retry_runs}",
                    estimated_impact="not estimated; repeated runs multiply compute",
                    recommended_action=(
                        "Check whether the runs are retries of the same failure or a schedule change, then review input growth and code changes."
                    ),
                    detail="This job ran at or above the retry threshold inside the lookback.",
                )
            )
        if runs < rules.job_min_samples or avg is None or peak is None or avg <= 0:
            below_samples = below_samples or runs < rules.job_min_samples
            continue
        if peak >= rules.job_duration_factor * avg:
            fired_outlier = True
            findings.append(
                _finding(
                    rule_id="job_duration_outlier",
                    workload="jobs",
                    resource=job_id,
                    status=FIRED,
                    severity="medium",
                    evidence=(
                        f"max_duration={peak}s vs avg_duration={avg}s across runs={runs}, "
                        f"factor={rules.job_duration_factor}"
                    ),
                    estimated_impact="not estimated; the outlier run consumed more than its baseline",
                    recommended_action=(
                        "Compare the outlier run with its job baseline, then review skew, input growth, and code or config changes."
                    ),
                    detail="One run of this job took far longer than the comparable baseline.",
                )
            )
    total_runs = sum(_int_or_none(row.get("runs")) or 0 for row in rows)
    if not fired_failed:
        findings.append(
            _finding(
                rule_id="job_failed_runs",
                workload="jobs",
                status=NOT_FIRED,
                severity="none",
                evidence=f"jobs={len(rows)}, runs={total_runs}",
                estimated_impact="none observed",
                detail=(
                    "No failed or timed-out job runs in the lookback. This is an observation over the rows read, not a permanent zero."
                    if rows
                    else "The job run timeline is readable and has no rows in the lookback."
                ),
            )
        )
    if not fired_retry:
        findings.append(
            _finding(
                rule_id="job_retry_pattern",
                workload="jobs",
                status=NOT_FIRED,
                severity="none",
                evidence=f"jobs={len(rows)}, runs={total_runs}",
                estimated_impact="none observed",
                detail="No job reached the retry threshold in the lookback.",
            )
        )
    if not fired_outlier:
        if below_samples:
            findings.append(
                _finding(
                    rule_id="job_duration_outlier",
                    workload="jobs",
                    status=INSUFFICIENT_DATA,
                    severity="unknown",
                    estimated_impact="unknown",
                    evidence=f"min_samples={rules.job_min_samples}",
                    detail="Some jobs have fewer runs than the minimum sample for a comparable duration baseline.",
                    next_step="Wait for more runs before comparing durations. A short history is not a stable baseline.",
                )
            )
        else:
            findings.append(
                _finding(
                    rule_id="job_duration_outlier",
                    workload="jobs",
                    status=NOT_FIRED,
                    severity="none",
                    evidence=f"jobs={len(rows)}",
                    estimated_impact="none observed",
                    detail="No job run exceeded the duration factor against its own baseline in the lookback.",
                )
            )
    return findings


def _expensive_query_rule(executor: SqlExecutor, days: int, rules: Thresholds) -> list[Finding]:
    try:
        rows = executor.query(expensive_queries_sql(days))
    except Exception as exc:
        return [_not_evaluated("sql_expensive_queries", "sql_warehouse", exc)]
    findings: list[Finding] = []
    for row in rows:
        duration = _int_or_none(row.get("execution_duration_ms"))
        scanned = _int_or_none(row.get("read_bytes"))
        reasons: list[str] = []
        if duration is not None and duration > rules.expensive_query_ms:
            reasons.append(f"execution {duration} ms > {rules.expensive_query_ms} ms")
        if scanned is not None and scanned > rules.expensive_read_bytes:
            reasons.append(f"read {scanned} bytes > {rules.expensive_read_bytes} bytes")
        if not reasons:
            continue
        findings.append(
            _finding(
                rule_id="sql_expensive_queries",
                workload="sql_warehouse",
                resource=str(row.get("statement_id") or "unknown"),
                status=FIRED,
                severity="medium",
                evidence=f"{'; '.join(reasons)}; executed_by={row.get('executed_by')}; status={row.get('execution_status')}",
                estimated_impact="not estimated; duration and scan volume are indicators, not savings",
                recommended_action=(
                    "Review the statement and its scan volume in query history. Check pruning, caching, and result reuse before re-running."
                ),
                detail=str(row.get("statement_preview") or ""),
            )
        )
    if findings:
        return findings
    detail = (
        f"The {len(rows)} longest statements in the lookback stayed under the duration and scan thresholds."
        if rows
        else "Query history returned no rows in the lookback."
    )
    return [
        _finding(
            rule_id="sql_expensive_queries",
            workload="sql_warehouse",
            status=NOT_FIRED,
            severity="none",
            evidence=f"statements checked={len(rows)}",
            estimated_impact="none observed",
            detail=detail,
        )
    ]


def _interactive_spike_rule(executor: SqlExecutor, days: int, rules: Thresholds) -> list[Finding]:
    return _daily_spike_rule(
        executor,
        days,
        rules,
        statement=interactive_daily_sql(days),
        rule_id="interactive_daily_spike",
        workload="interactive_serverless",
        min_usage=rules.spike_min_usage,
        unit="DBU",
        recommended_action=(
            "Check which notebooks ran that day (usage_metadata.notebook_id in billing) and whether the heavy day was expected work."
        ),
    )


def _job_dbu_spike_rule(executor: SqlExecutor, days: int, rules: Thresholds) -> list[Finding]:
    return _daily_spike_rule(
        executor,
        days,
        rules,
        statement=job_daily_sql(days),
        rule_id="job_dbu_spike",
        workload="jobs",
        min_usage=rules.job_spike_min_usage,
        unit="DBU",
        recommended_action=(
            "Compare the spike day with the job runs in the timeline: retries, larger inputs, or a code change burning more DBUs than the 30-day baseline."
        ),
    )


def _pipeline_spike_rule(executor: SqlExecutor, days: int, rules: Thresholds) -> list[Finding]:
    return _daily_spike_rule(
        executor,
        days,
        rules,
        statement=pipeline_daily_sql(days),
        rule_id="pipeline_daily_spike",
        workload="lakeflow_pipelines",
        min_usage=rules.pipeline_spike_min_usage,
        unit="DBU",
        recommended_action=(
            "Check whether the spike came from continuous mode or a full recomputation. Scheduled micro-batches (Trigger.AvailableNow) may meet the downstream SLA at lower cost."
        ),
    )


def _daily_spike_rule(
    executor: SqlExecutor,
    days: int,
    rules: Thresholds,
    *,
    statement: str,
    rule_id: str,
    workload: str,
    min_usage: float,
    unit: str,
    recommended_action: str,
) -> list[Finding]:
    """Generic day-spike detector: fires when a day exceeds the median active
    day by the spike factor while clearing the per-rule minimum usage floor.
    Reused by the interactive, jobs, and pipeline spike rules."""
    try:
        rows = executor.query(statement)
    except Exception as exc:
        return [_not_evaluated(rule_id, workload, exc)]
    series: list[tuple[str, float, str]] = []
    for row in rows:
        usage = _float_or_none(row.get("total_usage"))
        date = row.get("usage_date")
        if usage is None or date is None:
            return [
                _finding(
                    rule_id=rule_id,
                    workload=workload,
                    status=NOT_EVALUATED,
                    severity="unknown",
                    estimated_impact="unknown",
                    detail="A daily usage value could not be parsed from the billing rows.",
                    next_step="Fix the billing read, then re-run detection. Unparsed values are not zero usage.",
                )
            ]
        series.append((str(date), usage, str(row.get("estimated_priced_cost") or "")))
    if not series:
        return [
            _finding(
                rule_id=rule_id,
                workload=workload,
                status=NOT_FIRED,
                severity="none",
                evidence="days=0",
                estimated_impact="none observed",
                detail=f"No {workload} usage rows in the lookback.",
            )
        ]
    baseline = median([usage for _, usage, _ in series])
    findings: list[Finding] = []
    for date, usage, cost in series:
        if usage >= min_usage and usage > rules.spike_factor * baseline:
            findings.append(
                _finding(
                    rule_id=rule_id,
                    workload=workload,
                    resource=date,
                    status=FIRED,
                    severity="medium",
                    evidence=(
                        f"usage={usage} {unit} on {date} vs median={baseline} {unit}/day across {len(series)} active days; "
                        f"priced cost of the day={cost or '0'}"
                    ),
                    estimated_impact="observed cost shown; the avoidable part is not assumed",
                    recommended_action=recommended_action,
                    detail="Usage on this day was a multiple of the median active day.",
                )
            )
    if findings:
        return findings
    return [
        _finding(
            rule_id=rule_id,
            workload=workload,
            status=NOT_FIRED,
            severity="none",
            evidence=f"days={len(series)}, median={baseline}",
            estimated_impact="none observed",
            detail="No active day exceeded the spike factor with the minimum usage floor.",
        )
    ]


def _unpriced_rule(executor: SqlExecutor, days: int) -> list[Finding]:
    try:
        rows = executor.query(unpriced_sql(days))
    except Exception as exc:
        return [_not_evaluated("unpriced_sku_usage", "pricing", exc)]
    findings: list[Finding] = []
    for row in rows:
        findings.append(
            _finding(
                rule_id="unpriced_sku_usage",
                workload="pricing",
                resource=str(row.get("sku_name") or "unknown"),
                status=FIRED,
                severity="low",
                evidence=(
                    f"records={row.get('records')}; usage_quantity={row.get('usage_quantity')} {row.get('usage_unit')}"
                ),
                estimated_impact="unknown; no list price matched, and a zero rate was not assigned",
                recommended_action=(
                    "Keep the SKU visible in billing analysis. Request a price or contract rate; do not estimate it."
                ),
                detail="Usage with no matching list price. The cost is unknown, not zero.",
            )
        )
    if findings:
        return findings
    return [
        _finding(
            rule_id="unpriced_sku_usage",
            workload="pricing",
            status=NOT_FIRED,
            severity="none",
            evidence=f"skus={len(rows)}",
            estimated_impact="none observed",
            detail="Every usage record in the lookback matched a list price.",
        )
    ]


def _untagged_rule(executor: SqlExecutor, days: int) -> list[Finding]:
    try:
        rows = executor.query(untagged_usage_sql(days))
    except Exception as exc:
        return [_not_evaluated("untagged_interactive_usage", "notebooks", exc)]
    findings: list[Finding] = []
    for row in rows:
        notebook_id = str(row.get("notebook_id") or "")
        findings.append(
            _finding(
                rule_id="untagged_interactive_usage",
                workload="notebooks",
                resource=notebook_id or "interactive usage without a notebook id",
                status=FIRED,
                severity="low",
                evidence=(
                    f"records={row.get('records')}; usage_quantity={row.get('usage_quantity')} DBU with empty custom_tags"
                ),
                estimated_impact="none measured; tagging is a hygiene control that later cost attribution depends on",
                recommended_action=(
                    "Add custom tags (for example team or environment) to the notebooks and compute used for interactive work."
                ),
                detail="Interactive usage records carry no custom tags.",
            )
        )
    if findings:
        return findings
    return [
        _finding(
            rule_id="untagged_interactive_usage",
            workload="notebooks",
            status=NOT_FIRED,
            severity="none",
            evidence=f"notebooks={len(rows)}",
            estimated_impact="none observed",
            detail="Every interactive record in the lookback carries at least one custom tag.",
        )
    ]


def _classic_cluster_rule(executor: SqlExecutor) -> list[Finding]:
    try:
        rows = executor.query(classic_clusters_sql())
    except Exception as exc:
        return [_not_evaluated("classic_cluster_idle", "classic_interactive_cluster", exc)]
    if rows:
        return [
            _finding(
                rule_id="classic_cluster_idle",
                workload="classic_interactive_cluster",
                status=INSUFFICIENT_DATA,
                severity="unknown",
                estimated_impact="unknown",
                evidence="cluster rows present",
                detail=(
                    "The cluster inventory is readable and non-empty, but this POC does not read idle timestamps. "
                    "Nothing is terminated."
                ),
                next_step=(
                    "Read activity timestamps before planning any termination. A cluster row is not proof of idleness."
                ),
            )
        ]
    return [
        _finding(
            rule_id="classic_cluster_idle",
            workload="classic_interactive_cluster",
            status=NOT_FIRED,
            severity="none",
            evidence="cluster rows=0",
            estimated_impact="none observed",
            detail=(
                "No classic cluster inventory rows exist in this workspace. An empty inventory is not a saving of zero; "
                "there is simply no idle candidate to evaluate."
            ),
        )
    ]


def _warehouse_idle_rule(executor: SqlExecutor) -> list[Finding]:
    try:
        warehouse_rows = executor.query(warehouses_sql())
    except Exception as exc:
        return [_not_evaluated("warehouse_idle", "sql_warehouse", exc)]
    if not warehouse_rows:
        return [
            _finding(
                rule_id="warehouse_idle",
                workload="sql_warehouse",
                status=NOT_FIRED,
                severity="none",
                evidence="warehouse rows=0",
                estimated_impact="none observed",
                detail="No SQL warehouse inventory rows exist in this workspace. An empty inventory is not a saving of zero.",
            )
        ]
    try:
        events = executor.query(warehouse_events_sql())
    except Exception as exc:
        return [
            _finding(
                rule_id="warehouse_idle",
                workload="sql_warehouse",
                status=INSUFFICIENT_DATA,
                severity="unknown",
                estimated_impact="unknown",
                detail=(
                    "Warehouse inventory has rows, but warehouse events are unavailable: "
                    f"{short_error(exc)} Idle windows cannot be computed."
                ),
                next_step="Restore access to system.compute.warehouse_events before building an idle-warehouse rule.",
            )
        ]
    if not events:
        return [
            _finding(
                rule_id="warehouse_idle",
                workload="sql_warehouse",
                status=INSUFFICIENT_DATA,
                severity="unknown",
                estimated_impact="unknown",
                detail="Warehouse inventory has rows but the event table returned none in this probe.",
                next_step="Widen the event probe before computing idle windows.",
            )
        ]
    return [
        _finding(
            rule_id="warehouse_idle",
            workload="sql_warehouse",
            status=INSUFFICIENT_DATA,
            severity="unknown",
            estimated_impact="unknown",
            detail="This POC does not compute warehouse idle windows yet. Inventory and events are readable.",
            next_step="Implement the idle-window calculation on system.compute.warehouse_events before firing this rule.",
        )
    ]


def _cluster_auto_termination_rule(executor: SqlExecutor) -> list[Finding]:
    try:
        presence = executor.query(classic_clusters_sql())
    except Exception as exc:
        return [_not_evaluated("cluster_no_auto_termination", "classic_interactive_cluster", exc)]
    if not presence:
        return [
            _finding(
                rule_id="cluster_no_auto_termination",
                workload="classic_interactive_cluster",
                status=NOT_FIRED,
                severity="none",
                evidence="cluster rows=0",
                estimated_impact="none observed",
                detail=(
                    "No cluster inventory rows exist in this workspace, so no cluster is missing "
                    "auto-termination. An empty inventory is not a saving of zero."
                ),
            )
        ]
    try:
        rows = executor.query(cluster_auto_termination_sql())
    except Exception as exc:
        return [
            _finding(
                rule_id="cluster_no_auto_termination",
                workload="classic_interactive_cluster",
                status=INSUFFICIENT_DATA,
                severity="unknown",
                estimated_impact="unknown",
                detail=f"The cluster inventory is readable, but the auto-termination read failed: {short_error(exc)}",
                next_step="Restore the auto_termination_minutes read, then re-run detection.",
            )
        ]
    findings: list[Finding] = []
    for row in rows:
        minutes = _int_or_none(row.get("auto_termination_minutes"))
        findings.append(
            _finding(
                rule_id="cluster_no_auto_termination",
                workload="classic_interactive_cluster",
                resource=str(row.get("cluster_id") or "unknown"),
                status=FIRED,
                severity="medium",
                evidence=(
                    f"auto_termination={'none set' if minutes is None else str(minutes) + ' minutes'} "
                    f"on {row.get('cluster_name') or 'an unnamed cluster'}"
                ),
                estimated_impact="not estimated; idle minutes keep billing until the cluster stops",
                recommended_action=(
                    "Set auto-termination on the cluster, or stop it. Multi-node clusters left running between edits are the most common interactive waste."
                ),
                detail="The cluster has no effective auto-termination.",
            )
        )
    if findings:
        return findings
    return [
        _finding(
            rule_id="cluster_no_auto_termination",
            workload="classic_interactive_cluster",
            status=NOT_FIRED,
            severity="none",
            evidence="clusters present; violations=0",
            estimated_impact="none observed",
            detail="Every cluster in the inventory has an auto-termination policy.",
        )
    ]


def _warehouse_auto_stop_rule(executor: SqlExecutor) -> list[Finding]:
    try:
        presence = executor.query(warehouses_sql())
    except Exception as exc:
        return [_not_evaluated("warehouse_no_auto_stop", "sql_warehouse", exc)]
    if not presence:
        return [
            _finding(
                rule_id="warehouse_no_auto_stop",
                workload="sql_warehouse",
                status=NOT_FIRED,
                severity="none",
                evidence="warehouse rows=0",
                estimated_impact="none observed",
                detail="No SQL warehouse inventory rows exist in this workspace. An empty inventory is not a saving of zero.",
            )
        ]
    try:
        rows = executor.query(warehouse_auto_stop_sql())
    except Exception as exc:
        return [
            _finding(
                rule_id="warehouse_no_auto_stop",
                workload="sql_warehouse",
                status=INSUFFICIENT_DATA,
                severity="unknown",
                estimated_impact="unknown",
                detail=f"Warehouse inventory is readable, but the auto-stop read failed: {short_error(exc)}",
                next_step="Restore the auto_stop_minutes read, then re-run detection.",
            )
        ]
    findings: list[Finding] = []
    for row in rows:
        minutes = _int_or_none(row.get("auto_stop_minutes"))
        findings.append(
            _finding(
                rule_id="warehouse_no_auto_stop",
                workload="sql_warehouse",
                resource=str(row.get("warehouse_id") or "unknown"),
                status=FIRED,
                severity="medium",
                evidence=(
                    f"auto_stop={'none set' if minutes is None else str(minutes) + ' minutes'} "
                    f"on {row.get('warehouse_name') or 'an unnamed warehouse'}"
                ),
                estimated_impact="not estimated; an awake warehouse bills for every idle minute",
                recommended_action=(
                    "Set an auto-stop window on the warehouse, or schedule its stop. A warehouse kept awake around the clock is one of the largest recurring wastes."
                ),
                detail="The warehouse has no effective auto-stop.",
            )
        )
    if findings:
        return findings
    return [
        _finding(
            rule_id="warehouse_no_auto_stop",
            workload="sql_warehouse",
            status=NOT_FIRED,
            severity="none",
            evidence="warehouses present; violations=0",
            estimated_impact="none observed",
            detail="Every warehouse in the inventory has an auto-stop window.",
        )
    ]


def _scan_heavy_rule(executor: SqlExecutor, days: int, rules: Thresholds) -> list[Finding]:
    try:
        rows = executor.query(scan_heavy_queries_sql(days))
    except Exception as exc:
        return [_not_evaluated("sql_scan_heavy_queries", "sql_warehouse", exc)]
    findings: list[Finding] = []
    for row in rows:
        scanned = _int_or_none(row.get("read_bytes"))
        read_rows = _int_or_none(row.get("read_rows"))
        produced = _int_or_none(row.get("produced_rows"))
        if scanned is None or read_rows is None or produced is None:
            continue
        if scanned <= rules.scan_min_read_bytes:
            continue
        if produced > 0 and read_rows <= rules.scan_output_ratio * produced:
            continue
        ratio = "no rows returned" if produced == 0 else str(round(read_rows / produced, 1))
        findings.append(
            _finding(
                rule_id="sql_scan_heavy_queries",
                workload="sql_warehouse",
                resource=str(row.get("statement_id") or "unknown"),
                status=FIRED,
                severity="medium",
                evidence=(
                    f"read_bytes={scanned}; rows_read={read_rows}; rows_returned={produced}; ratio={ratio}"
                ),
                estimated_impact="not estimated; scan volume is an indicator, not a saving",
                recommended_action=(
                    "Review the statement for a missing partition filter, an unbounded scan, or SELECT *. Add pruning or a LIMIT before re-running."
                ),
                detail=str(row.get("statement_preview") or ""),
            )
        )
    if findings:
        return findings
    detail = (
        f"The {len(rows)} largest scans in the lookback returned a comparable number of rows."
        if rows
        else "Query history returned no scannable rows in the lookback."
    )
    return [
        _finding(
            rule_id="sql_scan_heavy_queries",
            workload="sql_warehouse",
            status=NOT_FIRED,
            severity="none",
            evidence=f"statements checked={len(rows)}",
            estimated_impact="none observed",
            detail=detail,
        )
    ]
