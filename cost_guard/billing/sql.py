"""Billing SQL validated against the workspace billing notebook.

The price match is the predicate that already returned rows:

- same cloud, sku_name, and usage_unit
- usage_end_time >= price_start_time
- price_end_time is null or usage_end_time < price_end_time

Overlapping price rows are reduced to one row per usage record so cost is
not doubled. Usage with no price stays in the unpriced view and is not
given a zero rate. Every record_type is kept so retractions still net out.
"""

from __future__ import annotations

from cost_guard.sqlutil import tagged, validated_lookback_days


def _usage_filter(lookback_days: int | None) -> str:
    if lookback_days is None:
        return ""
    days = validated_lookback_days(lookback_days)
    return f"WHERE usage_date >= current_date() - INTERVAL {days} DAYS"


def priced_usage_ctes(lookback_days: int | None) -> str:
    """CTEs that yield one candidate price per usage record, or a null price when none matches."""
    usage_filter = _usage_filter(lookback_days)
    return f"""
WITH usage_window AS (
    SELECT
        record_id,
        workspace_id,
        cloud,
        sku_name,
        billing_origin_product,
        usage_date,
        usage_start_time,
        usage_end_time,
        usage_quantity,
        usage_unit,
        record_type
    FROM system.billing.usage
    {usage_filter}
),
priced AS (
    SELECT
        u.record_id,
        u.workspace_id,
        u.cloud,
        u.sku_name,
        u.billing_origin_product,
        u.usage_date,
        u.usage_start_time,
        u.usage_end_time,
        u.usage_quantity,
        u.usage_unit,
        u.record_type,
        p.currency_code,
        CAST(p.pricing.default AS DECIMAL(18, 6)) AS default_price,
        CAST(p.pricing.effective_list.default AS DECIMAL(18, 6)) AS effective_list_price,
        ROW_NUMBER() OVER (
            PARTITION BY u.record_id
            ORDER BY
                CASE WHEN p.sku_name IS NULL THEN 1 ELSE 0 END ASC,
                p.price_start_time DESC NULLS LAST
        ) AS price_rank
    FROM usage_window u
    LEFT JOIN system.billing.list_prices p
        ON u.cloud = p.cloud
       AND u.sku_name = p.sku_name
       AND u.usage_unit = p.usage_unit
       AND u.usage_end_time >= p.price_start_time
       AND (
            p.price_end_time IS NULL
            OR u.usage_end_time < p.price_end_time
       )
)
""".strip()


def view_statements() -> list[tuple[str, str]]:
    """Idempotent schema and views. The priced view keeps the column names already in use."""
    priced = priced_usage_ctes(None)
    return [
        (
            "create_schema",
            """
CREATE SCHEMA IF NOT EXISTS cost_guard
COMMENT 'Cost Guard POC objects. Cost figures are indicative list prices, not invoices.'
""".strip(),
        ),
        (
            "vw_billing_usage",
            """
CREATE OR REPLACE VIEW cost_guard.vw_billing_usage
COMMENT 'Billing usage columns used by Cost Guard. All record types are included.'
AS
SELECT
    record_id,
    account_id,
    workspace_id,
    cloud,
    sku_name,
    billing_origin_product,
    usage_start_time,
    usage_end_time,
    usage_date,
    usage_quantity,
    usage_unit,
    usage_metadata,
    identity_metadata,
    custom_tags,
    record_type
FROM system.billing.usage
""".strip(),
        ),
        (
            "vw_sku_pricing",
            """
CREATE OR REPLACE VIEW cost_guard.vw_sku_pricing
COMMENT 'List price history. effective_list_price is the indicative rate.'
AS
SELECT
    sku_name,
    cloud,
    currency_code,
    usage_unit,
    pricing.default AS default_price,
    pricing.effective_list.default AS effective_list_price,
    price_start_time,
    price_end_time
FROM system.billing.list_prices
""".strip(),
        ),
        (
            "vw_estimated_billing_cost",
            f"""
CREATE OR REPLACE VIEW cost_guard.vw_estimated_billing_cost
COMMENT 'Indicative list price. One price match per usage record. Unpriced usage is excluded and listed in cost_guard.vw_billing_unpriced_usage. Not an invoice.'
AS
{priced}
SELECT
    record_id,
    workspace_id,
    cloud,
    sku_name,
    billing_origin_product,
    usage_date,
    usage_start_time,
    usage_end_time,
    usage_quantity,
    usage_unit,
    currency_code,
    default_price,
    effective_list_price,
    usage_quantity * default_price AS estimated_default_list_cost,
    usage_quantity * effective_list_price AS estimated_effective_list_cost,
    record_type
FROM priced
WHERE price_rank = 1
  AND effective_list_price IS NOT NULL
""".strip(),
        ),
        (
            "vw_billing_unpriced_usage",
            f"""
CREATE OR REPLACE VIEW cost_guard.vw_billing_unpriced_usage
COMMENT 'Usage with no matching list price. Quantity is retained and cost is unknown, not zero.'
AS
{priced}
SELECT
    record_id,
    workspace_id,
    cloud,
    sku_name,
    billing_origin_product,
    usage_date,
    usage_start_time,
    usage_end_time,
    usage_quantity,
    usage_unit,
    record_type
FROM priced
WHERE price_rank = 1
  AND effective_list_price IS NULL
""".strip(),
        ),
    ]


def product_usage_sql(lookback_days: int, *, identifiers: bool, serverless: bool) -> str:
    days = validated_lookback_days(lookback_days)
    columns = [
        "billing_origin_product",
        "COUNT(*) AS records",
        "CAST(SUM(usage_quantity) AS STRING) AS usage_quantity",
    ]
    check_id = "billing_products_plain"
    if identifiers:
        columns.extend(
            [
                "SUM(CASE WHEN usage_metadata.cluster_id IS NOT NULL THEN 1 ELSE 0 END) AS records_with_cluster_id",
                "SUM(CASE WHEN usage_metadata.warehouse_id IS NOT NULL THEN 1 ELSE 0 END) AS records_with_warehouse_id",
                "SUM(CASE WHEN usage_metadata.job_id IS NOT NULL THEN 1 ELSE 0 END) AS records_with_job_id",
                "SUM(CASE WHEN usage_metadata.job_run_id IS NOT NULL THEN 1 ELSE 0 END) AS records_with_job_run_id",
                "SUM(CASE WHEN usage_metadata.notebook_id IS NOT NULL THEN 1 ELSE 0 END) AS records_with_notebook_id",
                "SUM(CASE WHEN usage_metadata.dlt_pipeline_id IS NOT NULL THEN 1 ELSE 0 END) AS records_with_pipeline_id",
            ]
        )
        check_id = "billing_products_no_serverless"
    if serverless:
        columns.append(
            "SUM(CASE WHEN product_features.is_serverless THEN 1 ELSE 0 END) AS serverless_records"
        )
        check_id = "billing_products"
    columns.extend(
        [
            "CAST(MIN(usage_date) AS STRING) AS min_usage_date",
            "CAST(MAX(usage_date) AS STRING) AS max_usage_date",
        ]
    )
    body = f"""
SELECT
    {", ".join(columns)}
FROM system.billing.usage
WHERE usage_date >= current_date() - INTERVAL {days} DAYS
GROUP BY billing_origin_product
ORDER BY records DESC
"""
    return tagged(check_id, body)


def unpriced_sql(lookback_days: int) -> str:
    days = validated_lookback_days(lookback_days)
    body = f"""
{priced_usage_ctes(days)}
SELECT
    sku_name,
    usage_unit,
    COUNT(*) AS records,
    CAST(SUM(usage_quantity) AS STRING) AS usage_quantity
FROM priced
WHERE price_rank = 1
  AND effective_list_price IS NULL
GROUP BY sku_name, usage_unit
ORDER BY records DESC
"""
    return tagged("unpriced_skus", body)


def record_type_sql(lookback_days: int) -> str:
    days = validated_lookback_days(lookback_days)
    body = f"""
SELECT
    COALESCE(record_type, 'UNKNOWN') AS record_type,
    COUNT(*) AS records
FROM system.billing.usage
WHERE usage_date >= current_date() - INTERVAL {days} DAYS
GROUP BY COALESCE(record_type, 'UNKNOWN')
ORDER BY records DESC
"""
    return tagged("record_types", body)


def analysis_statements(lookback_days: int) -> list[tuple[str, str]]:
    """The billing notebook queries, with an explicit unpriced quantity."""
    days = validated_lookback_days(lookback_days)
    priced = priced_usage_ctes(days)
    aggregate = """
    CAST(SUM(usage_quantity) AS STRING) AS total_usage,
    CAST(SUM(CASE WHEN effective_list_price IS NULL THEN 0 ELSE usage_quantity * effective_list_price END) AS STRING) AS estimated_priced_effective_list_cost,
    CAST(SUM(CASE WHEN effective_list_price IS NULL THEN usage_quantity ELSE 0 END) AS STRING) AS unpriced_usage_quantity
FROM priced
WHERE price_rank = 1
"""
    return [
        (
            "sku_totals",
            tagged(
                "sku_totals",
                f"""
{priced}
SELECT
    sku_name,
    usage_unit,
    billing_origin_product,
    COUNT(*) AS record_count,
    {aggregate}
GROUP BY sku_name, usage_unit, billing_origin_product
ORDER BY estimated_priced_effective_list_cost DESC
""",
            ),
        ),
        (
            "product_cost",
            tagged(
                "product_cost",
                f"""
{priced}
SELECT
    billing_origin_product,
    sku_name,
    COUNT(*) AS record_count,
    {aggregate}
GROUP BY billing_origin_product, sku_name
ORDER BY estimated_priced_effective_list_cost DESC
""",
            ),
        ),
        (
            "daily_cost",
            tagged(
                "daily_cost",
                f"""
{priced}
SELECT
    usage_date,
    cloud,
    COUNT(DISTINCT record_id) AS billing_records,
    {aggregate}
GROUP BY usage_date, cloud
ORDER BY usage_date DESC
""",
            ),
        ),
        ("unpriced_skus", unpriced_sql(days)),
        ("identifier_coverage", product_usage_sql(days, identifiers=True, serverless=True)),
        ("record_types", record_type_sql(days)),
    ]
