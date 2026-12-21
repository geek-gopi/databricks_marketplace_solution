"""Text rendering and report persistence for notebook output."""

from __future__ import annotations

from typing import Any

from cost_guard.detection.models import FIRED, DetectionReport
from cost_guard.models import CoverageReport, ReportRow


def seed_rows(report: CoverageReport) -> list[ReportRow]:
    return [row for row in report.workloads if row.seed_path]


def stringify_rows(rows: list[dict]) -> list[dict[str, str]]:
    """Make Spark display deterministic and keep None visible as a blank, not a zero."""
    if not rows:
        return [{"info": "query returned no rows"}]
    keys: list[str] = []
    for row in rows:
        for key in row:
            if key not in keys:
                keys.append(str(key))
    rendered: list[dict[str, str]] = []
    for row in rows:
        rendered.append({key: "" if row.get(key) is None else str(row.get(key)) for key in keys})
    return rendered


def format_text(report: CoverageReport) -> str:
    lines = [
        f"Cost Guard coverage, {report.lookback_days}-day lookback, generated {report.generated_at}",
        "",
        "Workloads",
    ]
    for row in report.workloads:
        analyse = "can analyse" if row.can_analyse else "cannot analyse yet"
        lines.append(f"- {row.workload}: {row.status} ({analyse}). {row.detail}")
        lines.append(f"  Next: {row.next_step}")
        if row.seed_path:
            lines.append(f"  Seed: {row.seed_path}")
    lines.extend(["", "Evidence"])
    for row in report.evidence:
        count = "unknown" if row.row_count is None else str(row.row_count)
        lines.append(f"- {row.object_name or row.check_id}: {row.status}, rows={count}. {row.detail}")
    return "\n".join(lines)


def format_findings_text(report: DetectionReport) -> str:
    fired = report.fired
    lines = [
        f"Cost Guard detection, {report.lookback_days}-day lookback, generated {report.generated_at}",
        f"{len(fired)} of {len(report.findings)} findings fired.",
        "",
    ]
    for finding in report.findings:
        marker = "*" if finding.status == FIRED else "-"
        body = finding.evidence or finding.detail
        lines.append(f"{marker} {finding.rule_id} [{finding.status}] resource={finding.resource or 'n/a'}: {body}")
        if finding.status == FIRED:
            lines.append(f"    action: {finding.recommended_action}")
            lines.append(f"    impact: {finding.estimated_impact}")
        if finding.next_step:
            lines.append(f"    next: {finding.next_step}")
    return "\n".join(lines)


FINDINGS_TABLE = "cost_guard.findings_report_v1"
COVERAGE_TABLE = "cost_guard.coverage_report_v1"

_FINDINGS_COLUMNS = """run_id STRING,
    run_at STRING,
    rule_id STRING,
    workload STRING,
    resource STRING,
    status STRING,
    severity STRING,
    evidence STRING,
    estimated_impact STRING,
    recommended_action STRING,
    detail STRING,
    next_step STRING"""

_COVERAGE_COLUMNS = """run_id STRING,
    run_at STRING,
    level STRING,
    check_id STRING,
    workload STRING,
    object_name STRING,
    status STRING,
    can_analyse STRING,
    row_count STRING,
    min_time STRING,
    max_time STRING,
    detail STRING,
    next_step STRING,
    seed_path STRING"""


def stamped_rows(report: Any) -> list[dict[str, str]]:
    """Prefix every report row with the run identity so appends stay traceable."""
    return [{"run_id": report.generated_at, "run_at": report.generated_at, **row} for row in report.as_dicts()]


def save_report(spark: Any, table: str, columns: str, report: Any) -> None:
    """Create the report table when needed and append this run's rows."""
    spark.sql(f"CREATE TABLE IF NOT EXISTS {table} ({columns})")
    spark.createDataFrame(stamped_rows(report)).write.mode("append").saveAsTable(table)


def save_findings(spark: Any, report: DetectionReport) -> None:
    """Persist a detection run to cost_guard.findings_report_v1."""
    save_report(spark, FINDINGS_TABLE, _FINDINGS_COLUMNS, report)


def save_coverage(spark: Any, report: CoverageReport) -> None:
    """Persist a coverage run to cost_guard.coverage_report_v1."""
    save_report(spark, COVERAGE_TABLE, _COVERAGE_COLUMNS, report)
