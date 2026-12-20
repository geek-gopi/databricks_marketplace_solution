# Databricks notebook source
# /// script
# [tool.databricks.environment]
# environment_version = "6"
# ///
# MAGIC %md
# MAGIC # Cost Guard billing analysis
# MAGIC
# MAGIC Same questions as the exploratory billing notebook: SKU totals, product cost,
# MAGIC daily cost, unmatched prices, identifier coverage, and record types.
# MAGIC
# MAGIC Priced cost and unpriced quantity are separate. Unpriced quantity is not a cost of zero.
# MAGIC The price join is cloud + sku_name + usage_unit + the effective price window.

# COMMAND ----------

# MAGIC %run ./_bootstrap

# COMMAND ----------

try:
    dbutils.widgets.text("lookback_days", "30")
    lookback_days = int(dbutils.widgets.get("lookback_days"))
except Exception:
    lookback_days = 30

from cost_guard.billing.sql import analysis_statements
from cost_guard.reporting import stringify_rows
from cost_guard.runtime import SparkSqlExecutor
from cost_guard.sqlutil import check_id_from, classify_sql_error, short_error

executor = SparkSqlExecutor(spark)
for name, statement in analysis_statements(lookback_days):
    print(f"\n== {name} ==")
    try:
        rows = executor.query(statement)
        display(spark.createDataFrame(stringify_rows(rows)))
    except Exception as exc:
        print(check_id_from(statement), classify_sql_error(exc), short_error(exc))
        print("This query failed. The other queries still run. A failure is not a zero.")
