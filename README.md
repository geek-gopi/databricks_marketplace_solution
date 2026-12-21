# Databricks Cost Guard

Workspace coverage and billing analysis for the Cost Guard POC. It answers three questions in the workspace you run it in:

- Which of the charter workloads have telemetry that can be analysed?
- Which objects are missing, denied, or empty?
- Which of those gaps are fixed by creating a small workflow, and which are platform limits?

Detection rules and a dry-run remediation planner are included. They are scoped to the telemetry the coverage notebook confirms: billing, pricing, interactive serverless, notebooks, jobs, SQL query history, cluster inventory, and warehouse inventory. Idle classic cluster termination and idle warehouse windows stay not-evaluated until their telemetry exists, and no automated action executes.

## What the billing notebook already showed

`system.billing.usage` and `system.billing.list_prices` are readable in this Free Edition workspace. The extract contained interactive serverless notebook usage, a small amount of job usage, storage, networking, and a Genie SKU with no list price. It did not show classic cluster ids, SQL warehouse ids, or pipeline ids. This project does not treat that absence as zero cost. The coverage notebook checks the other system tables directly, because they were not part of that notebook.

The HTML export of that notebook contains account and identity values. Keep it out of a shared remote if other people will clone the repository.

## Run it in Databricks

1. Push this folder to Git and add the repo in Databricks (Repos or Git folder).
2. Open `notebooks/01_workspace_coverage` and run it top to bottom.
3. Open `notebooks/02_billing_views` when you want the `cost_guard` views created or replaced.
4. Open `notebooks/03_billing_analysis` for the SKU, product, and daily breakdown.
5. Open `notebooks/04_detection` to run the detection rules, see the findings, and see the dry-run remediation plan.
6. Open `Cost Guard Findings.lvdash.json` in the AI/BI dashboard editor for the visual view: KPI counters, findings by rule and severity, the findings table, the 30-day cost trend, unpriced SKUs, and telemetry coverage.

Set the `lookback_days` widget before running notebooks 01 and 03. The default is 30. No token or workspace URL is stored in the code. The notebooks use the identity of the person who runs them.

The coverage notebook appends `cost_guard.coverage_report_v1` when the current catalog allows it. The on-screen tables are the result even if that write is denied.

## How to read the workload rows

| Status | Meaning |
| --- | --- |
| `analyzable` | The telemetry needed for a first detector is present. |
| `partial` | Some of the telemetry is present. The `next_step` says what is still blocked. |
| `not_observed` | The read succeeded and this lookback has no rows for that workload. |
| `outside_lookback` | Rows exist outside the selected window. Widen the lookback before seeding anything. |
| `not_accessible` | The system table or permission is missing. Do not create that platform table. |
| `insufficient_data` | A field could not be validated. It is not counted as zero. |
| `informational` | Billing shows the product. This POC has no detector for it. |

`can_analyse=true` on a `partial` row means the available part can be analysed. It does not mean every rule for that workload is ready.

A seed path is set only when creating a workflow can produce telemetry this workspace can record:

- No interactive or notebook billing: run `notebooks/seeds/04_notebook_touch`.
- No job billing: create one job that runs `notebooks/seeds/01_job_touch` and run it once.
- No SQL billing, and you can create a SQL warehouse: run `notebooks/seeds/02_sql_touch.sql` in the SQL editor on that warehouse.
- Pipeline timeline exists and is empty: follow `notebooks/seeds/03_pipeline_ui`.

Do not seed a classic cluster termination test from this report. Free Edition often has no classic all-purpose cluster, and this probe does not prove an idle timestamp even when cluster rows exist.

## Billing rules

The price match is the one already confirmed in the workspace: same `cloud`, `sku_name`, and `usage_unit`, `usage_end_time >= price_start_time`, and `price_end_time` is null or `usage_end_time < price_end_time`. Overlapping price rows are reduced to one match per usage record. All `record_type` values are kept. Unpriced SKUs stay in `cost_guard.vw_billing_unpriced_usage` with their quantity and no invented rate. `estimated_priced_effective_list_cost` is list price, not an invoice.

## Detection and dry-run remediation

`notebooks/04_detection` runs the rule engine in `cost_guard/detection` and the planner in `cost_guard/remediation`.

Rules: `job_failed_runs`, `job_retry_pattern`, `job_duration_outlier`, `sql_expensive_queries`, `sql_scan_heavy_queries`, `interactive_daily_spike`, `job_dbu_spike`, `pipeline_daily_spike`, `unpriced_sku_usage`, `untagged_interactive_usage`, `classic_cluster_idle`, `cluster_no_auto_termination`, `warehouse_idle`, `warehouse_no_auto_stop`. A rule fires only on evidence. A failed read is `not_evaluated`, a short history is `insufficient_data`, and an empty source is `not_fired`. None of these is an impact of zero. Estimated impact shows what was observed and labels the avoidable part unknown rather than inventing a saving.

The planner in `cost_guard/remediation` maps fired findings to policies. Every default policy is advisory except one dry-run terminate for classic interactive clusters, and that policy has an empty allowlist. Nothing is terminated, and no destructive API is called. Planned and blocked actions are recorded as audit rows. The findings append `cost_guard.findings_report_v1` when the current catalog allows it; the on-screen tables are the result even when that write is denied.

See `ONBOARDING.md` for a guided walkthrough of the repo and `SOLUTION_STATUS.md` for the vision-vs-build alignment and roadmap.

## Local tests

From this folder, with Python 3.11 or newer:

```bash
python -m pip install pytest
python -m pytest
```

The tests use a scripted SQL executor. They do not connect to Databricks. On a Databricks workspace mount, run `PYTHONDONTWRITEBYTECODE=1 python -m pytest -p no:cacheprovider` because the mount does not support `__pycache__` directories.
