"""Detection rules as self-contained plug-ins.

Each rule owns one query and one judgement. ``Rule.run`` performs the
read and turns a failure into not_evaluated, so an evaluate function only
ever sees rows that were actually read. Rules that need a presence probe
plus a detail read (the inventory rules) use ``PresenceRule``.

Add a rule by writing its SQL in detection/sql.py, one evaluate function
here, and one entry in RULES. ``run_detection`` then picks it up without
any other edit; tests/test_review_fixes.py checks that every rule id
keeps a default remediation policy.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from statistics import median
from typing import Any

from cost_guard.billing.sql import unpriced_sql
from cost_guard.detection.models import (
    FIRED,
    INSUFFICIENT_DATA,
    NOT_EVALUATED,
    NOT_FIRED,
    Finding,
    Thresholds,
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
from cost_guard.sqlutil import SqlExecutor, short_error


@dataclass(frozen=True)
class Rule:
    """One query, one judgement. A failed read is not_evaluated by default."""

    id: str
    workload: str
    sql: Callable[[int], str]
    evaluate: Callable[[list[dict[str, Any]], Thresholds], list[Finding]]
    on_error: Callable[[BaseException], list[Finding]] | None = None

    def run(self, executor: SqlExecutor, days: int, thresholds: Thresholds) -> list[Finding]:
        try:
            rows = executor.query(self.sql(days))
        except Exception as exc:
            if self.on_error is not None:
                return self.on_error(exc)
            return [_not_evaluated(self.id, self.workload, exc)]
        return self.evaluate(rows, thresholds)


@dataclass(frozen=True)
class PresenceRule:
    """An inventory presence probe followed by a detail read.

    A presence failure is not_evaluated. An empty inventory is not_fired:
    there is no candidate to judge. A detail failure is insufficient_data:
    the inventory is readable but the rule could not compute its evidence.
    """

    id: str
    workload: str
    presence_sql: Callable[[int], str]
    detail_sql: Callable[[int], str]
    absent: Callable[[], list[Finding]]
    on_detail_error: Callable[[BaseException], list[Finding]]
    evaluate: Callable[[list[dict[str, Any]], Thresholds], list[Finding]]

    def run(self, executor: SqlExecutor, days: int, thresholds: Thresholds) -> list[Finding]:
        try:
            presence = executor.query(self.presence_sql(days))
        except Exception as exc:
            return [_not_evaluated(self.id, self.workload, exc)]
        if not presence:
            return self.absent()
        try:
            rows = executor.query(self.detail_sql(days))
        except Exception as exc:
            return self.on_detail_error(exc)
        return self.evaluate(rows, thresholds)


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


def _insufficient(
    rule_id: str,
    workload: str,
    *,
    detail: str,
    next_step: str,
    evidence: str = "",
) -> Finding:
    return _finding(
        rule_id=rule_id,
        workload=workload,
        status=INSUFFICIENT_DATA,
        severity="unknown",
        estimated_impact="unknown",
        evidence=evidence,
        detail=detail,
        next_step=next_step,
    )


def _not_fired(
    rule_id: str,
    workload: str,
    *,
    evidence: str,
    detail: str,
) -> Finding:
    return _finding(
        rule_id=rule_id,
        workload=workload,
        status=NOT_FIRED,
        severity="none",
        evidence=evidence,
        estimated_impact="none observed",
        detail=detail,
    )


def _jobs_not_evaluated(exc: BaseException) -> list[Finding]:
    return [
        _not_evaluated(rule, "jobs", exc)
        for rule in ("job_failed_runs", "job_retry_pattern", "job_duration_outlier")
    ]


def _jobs_evaluate(rows: list[dict[str, Any]], thresholds: Thresholds) -> list[Finding]:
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
        if runs >= thresholds.job_retry_runs:
            fired_retry = True
            findings.append(
                _finding(
                    rule_id="job_retry_pattern",
                    workload="jobs",
                    resource=job_id,
                    status=FIRED,
                    severity="medium",
                    evidence=f"runs={runs} in the lookback, threshold={thresholds.job_retry_runs}",
                    estimated_impact="not estimated; repeated runs multiply compute",
                    recommended_action=(
                        "Check whether the runs are retries of the same failure or a schedule change, then review input growth and code changes."
                    ),
                    detail="This job ran at or above the retry threshold inside the lookback.",
                )
            )
        if runs < thresholds.job_min_samples or avg is None or peak is None or avg <= 0:
            below_samples = below_samples or runs < thresholds.job_min_samples
            continue
        if peak >= thresholds.job_duration_factor * avg:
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
                        f"factor={thresholds.job_duration_factor}"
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
            _not_fired(
                "job_failed_runs",
                "jobs",
                evidence=f"jobs={len(rows)}, runs={total_runs}",
                detail=(
                    "No failed or timed-out job runs in the lookback. This is an observation over the rows read, not a permanent zero."
                    if rows
                    else "The job run timeline is readable and has no rows in the lookback."
                ),
            )
        )
    if not fired_retry:
        findings.append(
            _not_fired(
                "job_retry_pattern",
                "jobs",
                evidence=f"jobs={len(rows)}, runs={total_runs}",
                detail="No job reached the retry threshold in the lookback.",
            )
        )
    if not fired_outlier:
        if below_samples:
            findings.append(
                _insufficient(
                    "job_duration_outlier",
                    "jobs",
                    evidence=f"min_samples={thresholds.job_min_samples}",
                    detail="Some jobs have fewer runs than the minimum sample for a comparable duration baseline.",
                    next_step="Wait for more runs before comparing durations. A short history is not a stable baseline.",
                )
            )
        else:
            findings.append(
                _not_fired(
                    "job_duration_outlier",
                    "jobs",
                    evidence=f"jobs={len(rows)}",
                    detail="No job run exceeded the duration factor against its own baseline in the lookback.",
                )
            )
    return findings


def _expensive_queries_evaluate(rows: list[dict[str, Any]], thresholds: Thresholds) -> list[Finding]:
    findings: list[Finding] = []
    for row in rows:
        duration = _int_or_none(row.get("execution_duration_ms"))
        scanned = _int_or_none(row.get("read_bytes"))
        reasons: list[str] = []
        if duration is not None and duration > thresholds.expensive_query_ms:
            reasons.append(f"execution {duration} ms > {thresholds.expensive_query_ms} ms")
        if scanned is not None and scanned > thresholds.expensive_read_bytes:
            reasons.append(f"read {scanned} bytes > {thresholds.expensive_read_bytes} bytes")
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
        _not_fired(
            "sql_expensive_queries",
            "sql_warehouse",
            evidence=f"statements checked={len(rows)}",
            detail=detail,
        )
    ]


def _scan_heavy_evaluate(rows: list[dict[str, Any]], thresholds: Thresholds) -> list[Finding]:
    findings: list[Finding] = []
    for row in rows:
        scanned = _int_or_none(row.get("read_bytes"))
        read_rows = _int_or_none(row.get("read_rows"))
        produced = _int_or_none(row.get("produced_rows"))
        if scanned is None or read_rows is None or produced is None:
            continue
        if scanned <= thresholds.scan_min_read_bytes:
            continue
        if produced > 0 and read_rows <= thresholds.scan_output_ratio * produced:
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
        _not_fired(
            "sql_scan_heavy_queries",
            "sql_warehouse",
            evidence=f"statements checked={len(rows)}",
            detail=detail,
        )
    ]


def _spike_evaluate(
    *,
    rule_id: str,
    workload: str,
    min_usage: Callable[[Thresholds], float],
    unit: str,
    recommended_action: str,
) -> Callable[[list[dict[str, Any]], Thresholds], list[Finding]]:
    """Generic day-spike detector: fires when a day exceeds the median active
    day by the spike factor while clearing the per-rule minimum usage floor.
    Reused by the interactive, jobs, and pipeline spike rules."""

    def evaluate(rows: list[dict[str, Any]], thresholds: Thresholds) -> list[Finding]:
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
                _not_fired(
                    rule_id,
                    workload,
                    evidence="days=0",
                    detail=f"No {workload} usage rows in the lookback.",
                )
            ]
        baseline = median([usage for _, usage, _ in series])
        findings: list[Finding] = []
        floor = min_usage(thresholds)
        for date, usage, cost in series:
            if usage >= floor and usage > thresholds.spike_factor * baseline:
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
            _not_fired(
                rule_id,
                workload,
                evidence=f"days={len(series)}, median={baseline}",
                detail="No active day exceeded the spike factor with the minimum usage floor.",
            )
        ]

    return evaluate


def _unpriced_evaluate(rows: list[dict[str, Any]], thresholds: Thresholds) -> list[Finding]:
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
        _not_fired(
            "unpriced_sku_usage",
            "pricing",
            evidence=f"skus={len(rows)}",
            detail="Every usage record in the lookback matched a list price.",
        )
    ]


def _untagged_evaluate(rows: list[dict[str, Any]], thresholds: Thresholds) -> list[Finding]:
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
        _not_fired(
            "untagged_interactive_usage",
            "notebooks",
            evidence=f"notebooks={len(rows)}",
            detail="Every interactive record in the lookback carries at least one custom tag.",
        )
    ]


def _classic_cluster_evaluate(rows: list[dict[str, Any]], thresholds: Thresholds) -> list[Finding]:
    if rows:
        return [
            _insufficient(
                "classic_cluster_idle",
                "classic_interactive_cluster",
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
        _not_fired(
            "classic_cluster_idle",
            "classic_interactive_cluster",
            evidence="cluster rows=0",
            detail=(
                "No classic cluster inventory rows exist in this workspace. An empty inventory is not a saving of zero; "
                "there is simply no idle candidate to evaluate."
            ),
        )
    ]


def _no_clusters_present() -> list[Finding]:
    return [
        _not_fired(
            "cluster_no_auto_termination",
            "classic_interactive_cluster",
            evidence="cluster rows=0",
            detail=(
                "No cluster inventory rows exist in this workspace, so no cluster is missing "
                "auto-termination. An empty inventory is not a saving of zero."
            ),
        )
    ]


def _auto_termination_unreadable(exc: BaseException) -> list[Finding]:
    return [
        _insufficient(
            "cluster_no_auto_termination",
            "classic_interactive_cluster",
            detail=f"The cluster inventory is readable, but the auto-termination read failed: {short_error(exc)}",
            next_step="Restore the auto_termination_minutes read, then re-run detection.",
        )
    ]


def _auto_termination_evaluate(rows: list[dict[str, Any]], thresholds: Thresholds) -> list[Finding]:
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
        _not_fired(
            "cluster_no_auto_termination",
            "classic_interactive_cluster",
            evidence="clusters present; violations=0",
            detail="Every cluster in the inventory has an auto-termination policy.",
        )
    ]


def _no_warehouses_present() -> list[Finding]:
    return [
        _not_fired(
            "warehouse_no_auto_stop",
            "sql_warehouse",
            evidence="warehouse rows=0",
            detail="No SQL warehouse inventory rows exist in this workspace. An empty inventory is not a saving of zero.",
        )
    ]


def _warehouse_events_unreadable(exc: BaseException) -> list[Finding]:
    return [
        _insufficient(
            "warehouse_idle",
            "sql_warehouse",
            detail=(
                "Warehouse inventory has rows, but warehouse events are unavailable: "
                f"{short_error(exc)} Idle windows cannot be computed."
            ),
            next_step="Restore access to system.compute.warehouse_events before building an idle-warehouse rule.",
        )
    ]


def _warehouse_idle_evaluate(rows: list[dict[str, Any]], thresholds: Thresholds) -> list[Finding]:
    if not rows:
        return [
            _insufficient(
                "warehouse_idle",
                "sql_warehouse",
                detail="Warehouse inventory has rows but the event table returned none in this probe.",
                next_step="Widen the event probe before computing idle windows.",
            )
        ]
    return [
        _insufficient(
            "warehouse_idle",
            "sql_warehouse",
            detail="This POC does not compute warehouse idle windows yet. Inventory and events are readable.",
            next_step="Implement the idle-window calculation on system.compute.warehouse_events before firing this rule.",
        )
    ]


def _auto_stop_unreadable(exc: BaseException) -> list[Finding]:
    return [
        _insufficient(
            "warehouse_no_auto_stop",
            "sql_warehouse",
            detail=f"Warehouse inventory is readable, but the auto-stop read failed: {short_error(exc)}",
            next_step="Restore the auto_stop_minutes read, then re-run detection.",
        )
    ]


def _auto_stop_evaluate(rows: list[dict[str, Any]], thresholds: Thresholds) -> list[Finding]:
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
        _not_fired(
            "warehouse_no_auto_stop",
            "sql_warehouse",
            evidence="warehouses present; violations=0",
            detail="Every warehouse in the inventory has an auto-stop window.",
        )
    ]


RULES: tuple[Rule | PresenceRule, ...] = (
    Rule(
        id="job_failed_runs",
        workload="jobs",
        sql=job_run_stats_sql,
        evaluate=_jobs_evaluate,
        on_error=_jobs_not_evaluated,
    ),
    Rule(
        id="sql_expensive_queries",
        workload="sql_warehouse",
        sql=expensive_queries_sql,
        evaluate=_expensive_queries_evaluate,
    ),
    Rule(
        id="sql_scan_heavy_queries",
        workload="sql_warehouse",
        sql=scan_heavy_queries_sql,
        evaluate=_scan_heavy_evaluate,
    ),
    Rule(
        id="interactive_daily_spike",
        workload="interactive_serverless",
        sql=interactive_daily_sql,
        evaluate=_spike_evaluate(
            rule_id="interactive_daily_spike",
            workload="interactive_serverless",
            min_usage=lambda thresholds: thresholds.spike_min_usage,
            unit="DBU",
            recommended_action=(
                "Check which notebooks ran that day (usage_metadata.notebook_id in billing) and whether the heavy day was expected work."
            ),
        ),
    ),
    Rule(
        id="job_dbu_spike",
        workload="jobs",
        sql=job_daily_sql,
        evaluate=_spike_evaluate(
            rule_id="job_dbu_spike",
            workload="jobs",
            min_usage=lambda thresholds: thresholds.job_spike_min_usage,
            unit="DBU",
            recommended_action=(
                "Compare the spike day with the job runs in the timeline: retries, larger inputs, or a code change burning more DBUs than the 30-day baseline."
            ),
        ),
    ),
    Rule(
        id="pipeline_daily_spike",
        workload="lakeflow_pipelines",
        sql=pipeline_daily_sql,
        evaluate=_spike_evaluate(
            rule_id="pipeline_daily_spike",
            workload="lakeflow_pipelines",
            min_usage=lambda thresholds: thresholds.pipeline_spike_min_usage,
            unit="DBU",
            recommended_action=(
                "Check whether the spike came from continuous mode or a full recomputation. Scheduled micro-batches (Trigger.AvailableNow) may meet the downstream SLA at lower cost."
            ),
        ),
    ),
    Rule(
        id="unpriced_sku_usage",
        workload="pricing",
        sql=unpriced_sql,
        evaluate=_unpriced_evaluate,
    ),
    Rule(
        id="untagged_interactive_usage",
        workload="notebooks",
        sql=untagged_usage_sql,
        evaluate=_untagged_evaluate,
    ),
    Rule(
        id="classic_cluster_idle",
        workload="classic_interactive_cluster",
        sql=lambda days: classic_clusters_sql(),
        evaluate=_classic_cluster_evaluate,
    ),
    PresenceRule(
        id="cluster_no_auto_termination",
        workload="classic_interactive_cluster",
        presence_sql=lambda days: classic_clusters_sql(),
        detail_sql=lambda days: cluster_auto_termination_sql(),
        absent=_no_clusters_present,
        on_detail_error=_auto_termination_unreadable,
        evaluate=_auto_termination_evaluate,
    ),
    PresenceRule(
        id="warehouse_idle",
        workload="sql_warehouse",
        presence_sql=lambda days: warehouses_sql(),
        detail_sql=lambda days: warehouse_events_sql(),
        absent=_no_warehouses_present,
        on_detail_error=_warehouse_events_unreadable,
        evaluate=_warehouse_idle_evaluate,
    ),
    PresenceRule(
        id="warehouse_no_auto_stop",
        workload="sql_warehouse",
        presence_sql=lambda days: warehouses_sql(),
        detail_sql=lambda days: warehouse_auto_stop_sql(),
        absent=_no_warehouses_present,
        on_detail_error=_auto_stop_unreadable,
        evaluate=_auto_stop_evaluate,
    ),
)
