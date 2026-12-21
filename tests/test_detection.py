from cost_guard.detection.engine import Thresholds, run_detection
from cost_guard.detection.models import FIRED, INSUFFICIENT_DATA, NOT_EVALUATED, NOT_FIRED
from cost_guard.sqlutil import check_id_from


class ScriptedExecutor:
    def __init__(self, responses: dict):
        self.responses = responses
        self.calls: list[str] = []

    def query(self, statement: str):
        check_id = check_id_from(statement)
        self.calls.append(check_id)
        if check_id not in self.responses:
            raise AssertionError(f"Unexpected statement {check_id}")
        value = self.responses[check_id]
        if isinstance(value, Exception):
            raise value
        return value


def _responses():
    """The shapes the live Free Edition workspace returned for each detection query."""
    return {
        "detection_job_run_stats": [
            {
                "job_id": "10",
                "runs": 3,
                "failed_runs": 1,
                "avg_duration_seconds": "120.0",
                "max_duration_seconds": "300.0",
            }
        ],
        "detection_expensive_queries": [
            {
                "statement_id": "s1",
                "executed_by": "tester",
                "start_time": "2026-12-15",
                "execution_duration_ms": 900000,
                "read_bytes": 100,
                "execution_status": "FINISHED",
                "statement_preview": "SELECT * FROM wide",
            }
        ],
        "detection_interactive_daily": [
            {"usage_date": "2026-12-01", "total_usage": "1.0", "estimated_priced_cost": "0.5"},
            {"usage_date": "2026-12-02", "total_usage": "2.0", "estimated_priced_cost": "1.0"},
            {"usage_date": "2026-12-03", "total_usage": "20.0", "estimated_priced_cost": "10.0"},
        ],
        "unpriced_skus": [
            {"sku_name": "GENIE_FREE_USAGE", "usage_unit": "DBU", "records": 5, "usage_quantity": "6.0"}
        ],
        "detection_untagged_usage": [
            {"notebook_id": "123", "records": 7, "usage_quantity": "3.0"}
        ],
        "detection_classic_clusters": [],
        "detection_warehouses": Exception(
            "[DELTA_SHARING_PROVISIONING_STATE_NOT_ACTIVE] not synchronized"
        ),
        "detection_warehouse_events": Exception(
            "[DELTA_SHARING_PROVISIONING_STATE_NOT_ACTIVE] not synchronized"
        ),
        "detection_scan_heavy": [],
        "detection_job_daily": [],
        "detection_pipeline_daily": [],
        "detection_cluster_auto_termination": [],
        "detection_warehouse_auto_stop": [],
    }


def _by_rule(report):
    return {finding.rule_id: finding for finding in report.findings}


def test_rules_fire_on_observed_workspace_shapes():
    report = run_detection(ScriptedExecutor(_responses()), lookback_days=30)
    fired = {finding.rule_id: finding for finding in report.fired}

    assert "job_failed_runs" in fired
    assert fired["job_failed_runs"].resource == "10"
    assert "failed_runs=1 of runs=3" in fired["job_failed_runs"].evidence

    assert "sql_expensive_queries" in fired
    assert fired["sql_expensive_queries"].resource == "s1"
    assert "900000 ms" in fired["sql_expensive_queries"].evidence

    assert "interactive_daily_spike" in fired
    assert fired["interactive_daily_spike"].resource == "2026-12-03"
    assert "median=2.0" in fired["interactive_daily_spike"].evidence

    assert "unpriced_sku_usage" in fired
    assert fired["unpriced_sku_usage"].resource == "GENIE_FREE_USAGE"

    assert "untagged_interactive_usage" in fired
    assert fired["untagged_interactive_usage"].resource == "123"


def test_rules_that_cannot_fire_report_why():
    findings = _by_rule(run_detection(ScriptedExecutor(_responses()), lookback_days=30))

    assert findings["job_retry_pattern"].status == NOT_FIRED
    assert findings["job_duration_outlier"].status == INSUFFICIENT_DATA
    assert findings["classic_cluster_idle"].status == NOT_FIRED
    assert "not a saving of zero" in findings["classic_cluster_idle"].detail
    assert findings["warehouse_idle"].status == NOT_EVALUATED
    assert "DELTA_SHARING" in findings["warehouse_idle"].detail


def test_a_failed_read_is_not_a_zero_impact():
    responses = _responses()
    responses["detection_interactive_daily"] = Exception("[INSUFFICIENT_PERMISSIONS] denied")
    findings = _by_rule(run_detection(ScriptedExecutor(responses), lookback_days=30))

    assert findings["interactive_daily_spike"].status == NOT_EVALUATED
    assert findings["interactive_daily_spike"].estimated_impact == "unknown"
    assert "not an impact of zero" in findings["interactive_daily_spike"].next_step
    # The other rules still ran.
    assert findings["unpriced_sku_usage"].status == FIRED


def test_empty_sources_produce_not_fired_not_errors():
    responses = _responses()
    responses["detection_job_run_stats"] = []
    responses["detection_expensive_queries"] = []
    responses["detection_interactive_daily"] = []
    responses["unpriced_skus"] = []
    responses["detection_untagged_usage"] = []
    findings = _by_rule(run_detection(ScriptedExecutor(responses), lookback_days=30))

    for rule in (
        "job_failed_runs",
        "job_retry_pattern",
        "sql_expensive_queries",
        "interactive_daily_spike",
        "unpriced_sku_usage",
        "untagged_interactive_usage",
    ):
        assert findings[rule].status == NOT_FIRED, rule


def test_spike_respects_minimum_usage_floor():
    responses = _responses()
    responses["detection_interactive_daily"] = [
        {"usage_date": "2026-12-01", "total_usage": "0.01", "estimated_priced_cost": "0.005"},
        {"usage_date": "2026-12-02", "total_usage": "0.02", "estimated_priced_cost": "0.01"},
        {"usage_date": "2026-12-03", "total_usage": "0.5", "estimated_priced_cost": "0.25"},
    ]
    findings = _by_rule(
        run_detection(ScriptedExecutor(responses), lookback_days=30, thresholds=Thresholds())
    )
    assert findings["interactive_daily_spike"].status == NOT_FIRED


def test_job_duration_outlier_needs_min_samples():
    responses = _responses()
    responses["detection_job_run_stats"] = [
        {
            "job_id": "20",
            "runs": 6,
            "failed_runs": 0,
            "avg_duration_seconds": "100.0",
            "max_duration_seconds": "500.0",
        }
    ]
    findings = _by_rule(run_detection(ScriptedExecutor(responses), lookback_days=30))
    assert findings["job_duration_outlier"].status == FIRED
    assert findings["job_duration_outlier"].resource == "20"


def test_every_rule_query_is_tagged_and_lookback_validated():
    from cost_guard.detection.sql import rule_statements

    for _name, statement in rule_statements(30):
        check_id_from(statement)  # raises when the tag is missing


def test_timeline_slices_and_deleted_inventory_are_not_miscounted():
    from cost_guard.detection.sql import (
        classic_clusters_sql,
        cluster_auto_termination_sql,
        job_run_stats_sql,
        warehouse_auto_stop_sql,
        warehouses_sql,
    )

    job_sql = job_run_stats_sql(30)
    # The timeline's result_state enum is TIMED_OUT, not TIMEDOUT.
    assert "'TIMED_OUT'" in job_sql
    assert "'TIMEDOUT'" not in job_sql
    # INTERNAL_ERROR is not a documented result_state value; only real
    # terminal states are counted as failures.
    assert "'INTERNAL_ERROR'" not in job_sql
    # One row per run, not one per period slice, so a long run is not
    # counted several times.
    assert "PARTITION BY job_id, run_id" in job_sql
    assert "COUNT(DISTINCT run_id)" in job_sql

    # Clusters and warehouses are slow-changing inventory tables: only live
    # resources with their latest configuration can be violations.
    cluster_sql = cluster_auto_termination_sql()
    assert "delete_time IS NULL" in cluster_sql
    assert "PARTITION BY cluster_id" in cluster_sql

    warehouse_sql = warehouse_auto_stop_sql()
    assert "delete_time IS NULL" in warehouse_sql
    assert "PARTITION BY warehouse_id" in warehouse_sql

    assert "delete_time IS NULL" in classic_clusters_sql()
    assert "delete_time IS NULL" in warehouses_sql()


def test_new_de_workload_rules_fire_on_evidence():
    responses = _responses()
    responses["detection_classic_clusters"] = [{"row_present": 1}]
    responses["detection_cluster_auto_termination"] = [
        {"cluster_id": "c1", "cluster_name": "shared-dev", "auto_termination_minutes": None}
    ]
    responses["detection_warehouses"] = [{"row_present": 1}]
    responses["detection_warehouse_events"] = []
    responses["detection_warehouse_auto_stop"] = [
        {"warehouse_id": "w1", "warehouse_name": "Analytics", "auto_stop_minutes": 0}
    ]
    responses["detection_scan_heavy"] = [
        {
            "statement_id": "s9",
            "executed_by": "tester",
            "read_bytes": 5_000_000_000,
            "read_rows": 10_000_000,
            "produced_rows": 100,
            "statement_preview": "SELECT * FROM events",
        }
    ]
    responses["detection_job_daily"] = [
        {"usage_date": "2026-12-01", "total_usage": "0.01", "estimated_priced_cost": "0.001"},
        {"usage_date": "2026-12-02", "total_usage": "0.02", "estimated_priced_cost": "0.002"},
        {"usage_date": "2026-12-03", "total_usage": "5.0", "estimated_priced_cost": "0.5"},
    ]
    fired = {
        finding.rule_id: finding
        for finding in run_detection(ScriptedExecutor(responses), lookback_days=30).fired
    }

    assert fired["cluster_no_auto_termination"].resource == "c1"
    assert "none set" in fired["cluster_no_auto_termination"].evidence
    assert fired["warehouse_no_auto_stop"].resource == "w1"
    assert "auto_stop=0 minutes" in fired["warehouse_no_auto_stop"].evidence
    assert fired["sql_scan_heavy_queries"].resource == "s9"
    assert "rows_read=10000000" in fired["sql_scan_heavy_queries"].evidence
    assert fired["job_dbu_spike"].resource == "2026-12-03"
    assert "median=0.02" in fired["job_dbu_spike"].evidence


def test_compliant_clusters_and_warehouses_do_not_fire():
    responses = _responses()
    responses["detection_classic_clusters"] = [{"row_present": 1}]
    responses["detection_cluster_auto_termination"] = []
    responses["detection_warehouses"] = [{"row_present": 1}]
    responses["detection_warehouse_events"] = []
    responses["detection_warehouse_auto_stop"] = []
    findings = _by_rule(run_detection(ScriptedExecutor(responses), lookback_days=30))

    assert findings["cluster_no_auto_termination"].status == NOT_FIRED
    assert "violations=0" in findings["cluster_no_auto_termination"].evidence
    assert findings["warehouse_no_auto_stop"].status == NOT_FIRED
    assert "violations=0" in findings["warehouse_no_auto_stop"].evidence


def test_pipeline_spike_respects_minimum_usage_floor():
    responses = _responses()
    responses["detection_pipeline_daily"] = [
        {"usage_date": "2026-12-01", "total_usage": "0.001", "estimated_priced_cost": "0.0005"},
        {"usage_date": "2026-12-02", "total_usage": "0.002", "estimated_priced_cost": "0.001"},
        {"usage_date": "2026-12-03", "total_usage": "0.04", "estimated_priced_cost": "0.02"},
    ]
    findings = _by_rule(run_detection(ScriptedExecutor(responses), lookback_days=30))
    assert findings["pipeline_daily_spike"].status == NOT_FIRED
