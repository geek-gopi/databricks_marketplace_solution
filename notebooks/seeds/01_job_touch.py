# Databricks notebook source
# MAGIC %md
# MAGIC # Seed: one small job
# MAGIC
# MAGIC Use this only when the coverage report lists this file as a seed.
# MAGIC In Workflows, create a job with a single task that runs this notebook, then run it once.
# MAGIC That produces job billing. It does not create `system.lakeflow` tables if this edition
# MAGIC does not expose them, and it does not change an existing production job.
# MAGIC
# MAGIC Re-run `notebooks/01_workspace_coverage` after billing ingestion.

# COMMAND ----------
row_count = spark.range(1).count()
print(f"job touch completed, rows={row_count}")
