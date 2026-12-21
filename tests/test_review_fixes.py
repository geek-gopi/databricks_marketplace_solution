"""Regression tests for the code-review fixes.

They pin the bugs that were fixed (dead branches, a duplicate
SqlExecutor definition, an undocumented result_state value) and the
refactor invariants: one rule registry, one SqlExecutor, every rule keeps
a default remediation policy, and report persistence lives in the
package instead of notebook cells.
"""

from cost_guard import sqlutil, statuses
from cost_guard.coverage import assess, runner
from cost_guard.detection import engine, rules
from cost_guard.detection.models import DetectionReport, Finding
from cost_guard.detection.sql import job_run_stats_sql
from cost_guard.models import CoverageReport, ReportRow
from cost_guard.remediation.policy import default_policies
from cost_guard.reporting import (
    COVERAGE_TABLE,
    FINDINGS_TABLE,
    save_coverage,
    save_findings,
    stamped_rows,
)


class ScriptedExecutor:
    """Query responses keyed by the cost_guard_check tag."""

    def __init__(self, responses: dict):
        self.responses = responses

    def query(self, statement: str):
        value = self.responses[sqlutil.check_id_from(statement)]
        if isinstance(value, Exception):
            raise value
        return value


def test_sqlexecutor_is_defined_once_and_shared():
    assert engine.SqlExecutor is sqlutil.SqlExecutor
    assert runner.SqlExecutor is sqlutil.SqlExecutor


def test_job_failure_states_are_the_documented_enum():
    job_sql = job_run_stats_sql(30)
    assert "'TIMED_OUT'" in job_sql
    # INTERNAL_ERROR is not a result_state value in
    # system.lakeflow.job_run_timeline; counting it was checking our own
    # assumptions instead of the real table.
    assert "'INTERNAL_ERROR'" not in job_sql


def test_every_rule_id_has_a_default_policy():
    policy_rules = {policy.rule_id for policy in default_policies()}
    produced = {rule.id for rule in rules.RULES} | {
        # One query, three findings: the jobs stats rule reports all three.
        "job_retry_pattern",
        "job_duration_outlier",
    }
    assert produced == policy_rules


def test_rule_registry_preserves_the_engine_order():
    assert [rule.id for rule in rules.RULES] == [
        "job_failed_runs",
        "sql_expensive_queries",
        "sql_scan_heavy_queries",
        "interactive_daily_spike",
        "job_dbu_spike",
        "pipeline_daily_spike",
        "unpriced_sku_usage",
        "untagged_interactive_usage",
        "classic_cluster_idle",
        "cluster_no_auto_termination",
        "warehouse_idle",
        "warehouse_no_auto_stop",
    ]


def test_session_probe_falls_back_to_user_only_on_any_failure():
    status, detail = runner._session(
        ScriptedExecutor(
            {
                "session": Exception("[UNRESOLVED_COLUMN] current_catalog cannot be resolved"),
                "session_user_only": [{"current_user": "tester"}],
            }
        )
    )
    assert status == statuses.PARTIAL
    assert "current_user=tester" in detail


def test_session_probe_reports_error_when_both_reads_fail():
    status, detail = runner._session(
        ScriptedExecutor(
            {
                "session": Exception("[UNRESOLVED_COLUMN] current_catalog cannot be resolved"),
                "session_user_only": Exception("socket timeout"),
            }
        )
    )
    assert status == statuses.ERROR
    assert "socket timeout" in detail


def test_blocked_workload_is_always_insufficient_data():
    empty = assess._blocked_workload("interactive_serverless", "")
    assert empty.status == statuses.INSUFFICIENT_DATA
    assert empty.detail == "Required billing telemetry was not read."
    with_detail = assess._blocked_workload("jobs", "billing aggregate failed")
    assert with_detail.status == statuses.INSUFFICIENT_DATA
    assert with_detail.detail == "billing aggregate failed"


def test_classify_sql_error_returns_only_named_statuses():
    for message in (
        "[TABLE_OR_VIEW_NOT_FOUND] table missing",
        "[INSUFFICIENT_PERMISSIONS] denied",
        "[UNRESOLVED_COLUMN] nope",
        "socket timeout",
    ):
        assert sqlutil.classify_sql_error(Exception(message)) in statuses.READ_STATUSES


class FakeWriter:
    def __init__(self, frame):
        self.frame = frame

    def mode(self, value):
        self.frame.modes.append(value)
        return self

    def saveAsTable(self, name):
        self.frame.tables.append(name)
        return self


class FakeFrame:
    def __init__(self, rows):
        self.rows = rows
        self.modes = []
        self.tables = []

    @property
    def write(self):
        return FakeWriter(self)


class FakeSpark:
    def __init__(self):
        self.sql_statements = []
        self.frames = []

    def sql(self, statement):
        self.sql_statements.append(statement)

    def createDataFrame(self, rows):
        frame = FakeFrame(rows)
        self.frames.append(frame)
        return frame


def _finding_report():
    return DetectionReport(
        lookback_days=30,
        generated_at="2026-12-21T00:00:00+00:00",
        findings=[
            Finding(
                rule_id="r",
                workload="jobs",
                resource="",
                status="fired",
                severity="medium",
                evidence="e",
                estimated_impact="i",
                recommended_action="a",
                detail="d",
                next_step="n",
            )
        ],
    )


def test_stamped_rows_carry_the_run_id():
    report = _finding_report()
    rows = stamped_rows(report)
    assert rows[0]["run_id"] == report.generated_at
    assert rows[0]["run_at"] == report.generated_at
    assert rows[0]["rule_id"] == "r"


def test_save_findings_creates_then_appends():
    spark = FakeSpark()
    save_findings(spark, _finding_report())
    assert "CREATE TABLE IF NOT EXISTS" in spark.sql_statements[0]
    assert spark.frames[0].modes == ["append"]
    assert spark.frames[0].tables == [FINDINGS_TABLE]


def test_save_coverage_creates_then_appends():
    report = CoverageReport(
        lookback_days=30,
        generated_at="2026-12-21T00:00:00+00:00",
        rows=[
            ReportRow(
                level="workload",
                check_id="billing",
                workload="billing",
                object_name="system.billing.usage",
                status=statuses.ANALYZABLE,
                can_analyse=True,
                row_count=10,
                min_time="2026-12-01",
                max_time="2026-12-16",
                detail="readable",
                next_step="analyse",
            )
        ],
    )
    spark = FakeSpark()
    save_coverage(spark, report)
    assert "CREATE TABLE IF NOT EXISTS" in spark.sql_statements[0]
    assert spark.frames[0].modes == ["append"]
    assert spark.frames[0].tables == [COVERAGE_TABLE]
    assert spark.frames[0].rows[0]["run_id"] == report.generated_at
