# Databricks notebook source
# /// script
# [tool.databricks.environment]
# environment_version = "6"
# ///
# MAGIC %md
# MAGIC # Cost Guard workspace coverage
# MAGIC
# MAGIC Checks which Cost Guard workloads this workspace can analyse.
# MAGIC A missing system table stays missing. An empty table stays empty.
# MAGIC Neither result is stored as zero cost.
# MAGIC
# MAGIC The notebook only reads metadata and system tables, then appends a coverage report.
# MAGIC It does not change clusters, jobs, warehouses, or pipelines.

# COMMAND ----------

# MAGIC %run ./_bootstrap

# COMMAND ----------

try:
    dbutils.widgets.text("lookback_days", "30")
    lookback_days = int(dbutils.widgets.get("lookback_days"))
except Exception:
    lookback_days = 30

from cost_guard.coverage.runner import run_coverage
from cost_guard.reporting import format_text, seed_rows
from cost_guard.runtime import SparkSqlExecutor

report = run_coverage(SparkSqlExecutor(spark), lookback_days=lookback_days)
print(format_text(report))

# COMMAND ----------

# MAGIC %md
# MAGIC ## Workloads
# MAGIC `can_analyse=true` means there is enough evidence to design a detector.
# MAGIC `partial` means only part of that detector's telemetry is present.
# MAGIC `not_observed` means the read succeeded and no workload rows were present.
# MAGIC `not_accessible` means the platform object or permission is missing.
# MAGIC `insufficient_data` means the probe could not validate the field, so it did not count it as zero.

# COMMAND ----------

workload_rows = [row.as_dict() for row in report.workloads]
display(spark.createDataFrame(workload_rows))

# COMMAND ----------

# MAGIC %md
# MAGIC ## Evidence

# COMMAND ----------

evidence_rows = [row.as_dict() for row in report.evidence]
display(spark.createDataFrame(evidence_rows))

# COMMAND ----------

# MAGIC %md
# MAGIC ## Workflows worth creating
# MAGIC A seed is recommended only when running it can produce telemetry this workspace is able to record.
# MAGIC Classic cluster termination is not seeded. Missing platform tables are not created here.

# COMMAND ----------

seeds = [row.as_dict() for row in seed_rows(report)]
if seeds:
    display(spark.createDataFrame(seeds))
else:
    print("No seed workflow is required. Read next_step on rows that are not_accessible or insufficient_data.")

# COMMAND ----------

from cost_guard.reporting import save_coverage

try:
    save_coverage(spark, report)
    print("Appended cost_guard.coverage_report_v1")
except Exception as exc:
    print("Coverage results are shown above. The report table was not written.")
    print(exc)
