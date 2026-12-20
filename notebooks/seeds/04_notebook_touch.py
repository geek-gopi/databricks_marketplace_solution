# Databricks notebook source
# MAGIC %md
# MAGIC # Seed: interactive notebook usage
# MAGIC
# MAGIC Run this notebook once when the coverage report says interactive or notebook billing was not observed.
# MAGIC Wait for billing ingestion, then re-run `notebooks/01_workspace_coverage`.
# MAGIC This produces serverless interactive usage. It does not create a classic all-purpose cluster.

# COMMAND ----------
row_count = spark.range(1).count()
print(f"notebook touch completed, rows={row_count}")
