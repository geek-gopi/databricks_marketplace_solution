from cost_guard.coverage.assess import assess_workloads
from cost_guard.models import ProductUsage, UnpricedSku
from tests.support import facts, table


def _product(name: str, records: int, **identifiers: int) -> ProductUsage:
    return ProductUsage(
        billing_origin_product=name,
        records=records,
        usage_quantity="1.0000",
        records_with_cluster_id=identifiers.get("cluster", 0),
        records_with_warehouse_id=identifiers.get("warehouse", 0),
        records_with_job_id=identifiers.get("job", 0),
        records_with_job_run_id=identifiers.get("job_run", 0),
        records_with_notebook_id=identifiers.get("notebook", 0),
        records_with_pipeline_id=identifiers.get("pipeline", 0),
        serverless_records=identifiers.get("serverless", records),
        min_usage_date="2026-12-01",
        max_usage_date="2026-12-16",
    )


def _by_name(rows):
    return {row.workload: row for row in rows}


def test_billing_export_shape_does_not_invent_missing_workloads():
    """Shape observed in the billing notebook: serverless interactive, one job, no warehouse or pipeline."""
    observed = facts(
        products=[
            _product("INTERACTIVE", 22, notebook=22, serverless=22),
            _product("JOBS", 1, job=1, job_run=1, serverless=1),
            _product("DEFAULT_STORAGE", 208, serverless=0),
            _product("NETWORKING", 27, serverless=0),
            _product("GENIE", 21, serverless=0),
        ],
        unpriced=[UnpricedSku("GENIE_FREE_USAGE", "DBU", 21, "3.8819")],
    )
    workloads = _by_name(assess_workloads(observed))

    assert workloads["interactive_serverless"].status == "analyzable"
    assert workloads["notebooks"].can_analyse is True
    assert workloads["classic_interactive_cluster"].status == "not_observed"
    assert workloads["classic_interactive_cluster"].can_analyse is False
    assert workloads["classic_interactive_cluster"].seed_path == ""
    assert "termination" in workloads["classic_interactive_cluster"].next_step

    assert workloads["jobs"].status == "partial"
    assert workloads["jobs"].can_analyse is True
    assert workloads["jobs"].seed_path == ""
    assert "not zero failures" in workloads["jobs"].next_step

    assert workloads["sql_warehouse"].seed_path == "notebooks/seeds/02_sql_touch.sql"
    assert workloads["sql_warehouse"].can_analyse is False
    assert "zero-cost" in workloads["sql_warehouse"].next_step

    assert workloads["lakeflow_pipelines"].status == "not_accessible"
    assert workloads["lakeflow_pipelines"].seed_path == ""
    assert "zero throughput" in workloads["lakeflow_pipelines"].next_step

    assert workloads["pricing"].status == "partial"
    assert "GENIE_FREE_USAGE" in workloads["pricing"].detail
    assert "zero rate" in workloads["pricing"].next_step
    assert workloads["billing_product_genie"].status == "informational"
    assert workloads["billing_product_default_storage"].status == "informational"


def test_permission_denied_is_not_a_zero_count():
    denied = facts(
        tables={
            **facts().tables,
            "system.billing.usage": table("permission_denied", detail="INSUFFICIENT_PERMISSIONS"),
        },
        products=None,
        products_status="skipped",
        products_detail="INSUFFICIENT_PERMISSIONS",
        identifier_status="not_evaluated",
        unpriced=None,
        unpriced_status="skipped",
        record_types=None,
    )
    workloads = _by_name(assess_workloads(denied))
    assert workloads["billing"].status == "not_accessible"
    assert workloads["billing"].row_count is None
    assert workloads["interactive_serverless"].can_analyse is False
    assert workloads["jobs"].row_count is None


def test_empty_usage_is_an_empty_extract():
    empty = facts(
        tables={**facts().tables, "system.billing.usage": table("empty", row_count=0)},
        products=[],
        products_status="empty",
        identifier_status="ok",
    )
    workloads = _by_name(assess_workloads(empty))
    assert workloads["billing"].status == "not_observed"
    assert "not a zero-cost" in workloads["billing"].detail
    assert workloads["jobs"].seed_path.endswith("01_job_touch.py")


def test_rows_outside_lookback_do_not_request_a_seed():
    stale = facts(
        tables={
            **facts().tables,
            "system.billing.usage": table("outside_lookback", row_count=0, detail="Rows exist outside the window."),
        },
        products=[],
    )
    workloads = _by_name(assess_workloads(stale))
    assert workloads["billing"].status == "outside_lookback"
    assert workloads["jobs"].seed_path == ""
    assert "Increase lookback_days" in workloads["jobs"].next_step


def test_readable_pipeline_table_can_use_a_seed():
    ready = facts(
        tables={
            **facts().tables,
            "system.lakeflow.pipeline_update_timeline": table("empty", row_count=0),
        }
    )
    workloads = _by_name(assess_workloads(ready))
    assert workloads["lakeflow_pipelines"].status == "not_observed"
    assert workloads["lakeflow_pipelines"].seed_path.endswith("03_pipeline_ui.py")
