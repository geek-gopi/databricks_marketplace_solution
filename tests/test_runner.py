from cost_guard.coverage.runner import run_coverage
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


def _columns():
    rows = []
    for column in ("usage_date", "usage_end_time", "usage_quantity", "sku_name"):
        rows.append({"table_schema": "billing", "table_name": "usage", "column_name": column})
    rows.append({"table_schema": "billing", "table_name": "list_prices", "column_name": "price_start_time"})
    return rows


def _product(**kwargs):
    base = {
        "billing_origin_product": "INTERACTIVE",
        "records": 1,
        "usage_quantity": "1",
        "records_with_cluster_id": 0,
        "records_with_warehouse_id": 0,
        "records_with_job_id": 0,
        "records_with_job_run_id": 0,
        "records_with_notebook_id": 1,
        "records_with_pipeline_id": 0,
        "serverless_records": 1,
        "min_usage_date": "2026-12-01",
        "max_usage_date": "2026-12-16",
    }
    base.update(kwargs)
    return base


def test_probe_continues_when_other_system_tables_are_absent():
    executor = ScriptedExecutor(
        {
            "session": [{"current_user": "tester", "current_catalog": "main"}],
            "inventory_tables": [
                {"table_schema": "billing", "table_name": "usage"},
                {"table_schema": "billing", "table_name": "list_prices"},
            ],
            "inventory_columns": _columns(),
            "table_sample:system.billing.usage": [{"row_present": 1}],
            "table_stats:system.billing.usage": [
                {"row_count": 4, "min_time": "2026-12-01", "max_time": "2026-12-16"}
            ],
            "table_sample:system.billing.list_prices": [{"row_present": 1}],
            "table_stats:system.billing.list_prices": [
                {"row_count": 10, "min_time": "2013-01-01", "max_time": "2026-01-01"}
            ],
            "billing_products": [
                _product(),
                _product(
                    billing_origin_product="JOBS",
                    records=1,
                    records_with_notebook_id=0,
                    records_with_job_id=1,
                    records_with_job_run_id=1,
                ),
            ],
            "unpriced_skus": [
                {"sku_name": "GENIE_FREE_USAGE", "usage_unit": "DBU", "records": 2, "usage_quantity": "1.5"}
            ],
            "record_types": [{"record_type": "ORIGINAL", "records": 4}],
        }
    )
    report = run_coverage(executor, lookback_days=30)
    workloads = {row.workload: row for row in report.workloads}
    assert workloads["interactive_serverless"].can_analyse is True
    assert workloads["classic_interactive_cluster"].status == "not_observed"
    assert workloads["jobs"].status == "partial"
    assert workloads["sql_warehouse"].seed_path
    evidence = {row.object_name: row for row in report.evidence}
    assert evidence["system.compute.clusters"].status == "not_found"
    assert evidence["system.compute.clusters"].row_count is None
    assert "table_sample:system.compute.clusters" not in executor.calls
    assert "GENIE_FREE_USAGE" in workloads["pricing"].detail


def test_permission_error_does_not_run_the_product_aggregate():
    executor = ScriptedExecutor(
        {
            "session": [{"current_user": "tester", "current_catalog": "main"}],
            "inventory_tables": [{"table_schema": "billing", "table_name": "usage"}],
            "inventory_columns": _columns(),
            "table_sample:system.billing.usage": Exception("[INSUFFICIENT_PERMISSIONS] denied"),
        }
    )
    report = run_coverage(executor, lookback_days=30)
    billing = next(row for row in report.workloads if row.workload == "billing")
    assert billing.status == "not_accessible"
    assert billing.row_count is None
    assert "billing_products" not in executor.calls


def test_empty_table_does_not_request_a_count():
    executor = ScriptedExecutor(
        {
            "session": [{"current_user": "tester", "current_catalog": "main"}],
            "inventory_tables": [{"table_schema": "billing", "table_name": "usage"}],
            "inventory_columns": _columns(),
            "table_sample:system.billing.usage": [],
        }
    )
    report = run_coverage(executor, lookback_days=7)
    billing = next(row for row in report.workloads if row.workload == "billing")
    assert billing.status == "not_observed"
    assert billing.row_count == 0
    assert "table_stats:system.billing.usage" not in executor.calls
