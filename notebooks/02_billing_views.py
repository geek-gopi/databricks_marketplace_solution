# Databricks notebook source
# /// script
# [tool.databricks.environment]
# environment_version = "6"
# ///
# MAGIC %md
# MAGIC # Cost Guard billing views
# MAGIC
# MAGIC Recreates the billing views in the current catalog schema `cost_guard`.
# MAGIC
# MAGIC `vw_estimated_billing_cost` keeps one list-price match per usage record.
# MAGIC Usage with no list price is not given a zero rate. Those rows are in
# MAGIC `vw_billing_unpriced_usage`. Every `record_type` is retained so retractions
# MAGIC still reduce the total. The amounts are indicative list prices, not invoices.

# COMMAND ----------

# MAGIC %run ./_bootstrap

# COMMAND ----------

from cost_guard.billing.sql import view_statements

for name, statement in view_statements():
    print(name)
    spark.sql(statement)

print("Views are ready in schema cost_guard.")

# COMMAND ----------

display(spark.sql(
    """
    SELECT sku_name, usage_unit, billing_origin_product,
           COUNT(*) AS records,
           CAST(SUM(usage_quantity) AS STRING) AS usage_quantity
    FROM cost_guard.vw_billing_unpriced_usage
    GROUP BY sku_name, usage_unit, billing_origin_product
    ORDER BY records DESC
    """
))
