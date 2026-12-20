from cost_guard.billing.sql import analysis_statements, view_statements
from cost_guard.catalog import TABLES
from cost_guard.sqlutil import validated_lookback_days


CHARTER_TABLES = {
    "system.billing.usage",
    "system.billing.list_prices",
    "system.compute.clusters",
    "system.compute.warehouses",
    "system.compute.warehouse_events",
    "system.query.history",
    "system.lakeflow.job_run_timeline",
    "system.lakeflow.job_task_run_timeline",
    "system.lakeflow.pipeline_update_timeline",
}


def test_catalog_includes_charter_tables():
    names = {spec.name for spec in TABLES}
    assert CHARTER_TABLES <= names


def test_lookback_rejects_unsafe_values():
    for value in (0, 367, True, -1):
        try:
            validated_lookback_days(value)  # type: ignore[arg-type]
        except ValueError:
            continue
        raise AssertionError(f"{value!r} should have been rejected")
    assert validated_lookback_days(30) == 30


def test_priced_view_preserves_validated_price_match_and_corrections():
    views = dict(view_statements())
    priced = views["vw_estimated_billing_cost"]
    unpriced = views["vw_billing_unpriced_usage"]
    assert "u.cloud = p.cloud" in priced
    assert "u.sku_name = p.sku_name" in priced
    assert "u.usage_unit = p.usage_unit" in priced
    assert "u.usage_end_time >= p.price_start_time" in priced
    assert "u.usage_end_time < p.price_end_time" in priced
    assert "price_rank = 1" in priced
    assert "record_type = 'ORIGINAL'" not in priced
    assert "FROM (\nWITH" not in priced
    assert "effective_list_price IS NULL" in unpriced
    assert "estimated_default_list_cost" not in unpriced


def test_daily_analysis_keeps_unpriced_quantity_separate():
    statements = dict(analysis_statements(30))
    daily = statements["daily_cost"]
    assert "estimated_priced_effective_list_cost" in daily
    assert "unpriced_usage_quantity" in daily
    assert "record_type = 'ORIGINAL'" not in daily
    assert "INTERVAL 30 DAYS" in daily
    assert "NULLS LAST" in daily
