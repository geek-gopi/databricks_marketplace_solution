# Solution Status — vision vs. current build

Date: 2026-12-20. Live results below come from the detection run of 2026-12-20T14:21 UTC in this Free Edition workspace (30-day lookback, 18 findings, 7 fired).

## New-environment readiness (the "does it study cost proactively" question)

Yes, and it is the first thing the project does. `run_coverage` inventories the system tables dynamically from `system.information_schema`, probes each table for readability, row counts, and time windows, and classifies every failure with a short error. Detection then runs rules against the telemetry the probe confirmed, and every rule self-guards: a blocked read is `not_evaluated`, an empty source is `not_fired`, a short history is `insufficient_data`. None of these is ever reported as a saving or an impact of zero. Demonstrated live: 22 system tables discovered, blocked tables classified with their error text, and detection still produced a full 18-finding report.

## Charter workloads — vision vs. build

| # | Workload (from the original vision) | Status | What exists today | Live result (2026-12-20) | Remaining gap |
| --- | --- | --- | --- | --- | --- |
| 1 | All-purpose interactive compute: idle clusters, no auto-termination | Partial | `classic_cluster_idle` (probe-based), `cluster_no_auto_termination` (fires per cluster with no termination policy) | `cluster_no_auto_termination` not_fired (cluster rows=0); `classic_cluster_idle` not_fired | Idle-window calculation on cluster event timestamps; this Free Edition workspace has no classic cluster inventory to exercise it |
| 2 | SQL warehouses: 24/7 awake, runaway ad-hoc queries | Partial | `warehouse_no_auto_stop`, `sql_expensive_queries`, `sql_scan_heavy_queries` (scan-to-output ratio); `warehouse_idle` scaffolded | `warehouse_no_auto_stop` not_fired (warehouses present; violations=0 — the warehouse has auto-stop); both SQL rules not_fired (50 statements checked) | Warehouse idle-window calculation on `warehouse_events` (currently `insufficient_data`); no runaway-query prevention |
| 3 | Scheduled batch Lakeflow jobs: infinite retries, skew, DBU-per-GB baseline | Partial | `job_failed_runs`, `job_retry_pattern`, `job_duration_outlier`, `job_dbu_spike` | All evaluated; only one job with one run exists here, so the duration outlier is `insufficient_data` and the spike rule correctly did not fire | DBU-per-GB efficiency vs 30-day baseline; skew detection; needs a workspace with real job history |
| 4 | Interactive notebook executions: overnight leaks, full-table scans, serverless performance mode | Best covered | `interactive_daily_spike` (median baseline), `untagged_interactive_usage` (per notebook), `unpriced_sku_usage` | Spike FIRED on 2026-12-16 (4.623 DBU vs median 0.516, priced $3.467); 5 untagged notebooks; 22 DBU unpriced Genie | Session/overnight-leak detection (execution start/end per session); serverless performance mode analysis; cell-level partition-filter checks |
| 5 | DLT / streaming: continuous vs Trigger.AvailableNow, over-provisioning, full recomputes | Scaffolded | `pipeline_daily_spike` (billing-based, median baseline) | not_fired (days=0 — no pipeline billing in this workspace) | Continuous-vs-triggered comparison, over-provisioning, full-recompute detection; the pipeline timeline table is not readable in this environment |

## Differentiator pillars — vision vs. build

| Pillar | Status | What exists | Gap |
| --- | --- | --- | --- |
| 1. In-workspace real-time prevention (catch a runaway while it runs, zero egress, App-based) | Not met — retrospective | Detection runs on demand inside the workspace with the runner's identity; no data leaves | Everything is after-the-fact. No Databricks App, no streaming hook, no in-flight cancel. The App layer is not started |
| 2. Efficiency guardrails as code (DBU-per-GB + lineage, policy-as-code YAML/JSON thresholds) | Partial | All thresholds in one frozen `Thresholds` dataclass; tagged SQL per rule; allowlist policies | Thresholds are Python, not a YAML/JSON policy file; no DBU-per-GB metric; no Unity Catalog lineage join to tie a finding to a table or pipeline |
| 3. Human-in-the-loop + GitOps (auto low-risk cleanup, Slack/Teams approval cards, UC-tag routing, Terraform/DAB PRs, rollback) | Skeleton | Policy engine (advisory/dry-run/execute), allowlist, audit rows, execute mode hard-blocked | No Slack/Teams cards; no UC-tag routing of approvals; no Terraform or DAB PR generation; no automated rollback beyond the audit trail |

## Engineering quality (senior-developer review)

Strengths: protocol-based `SqlExecutor` (dependency inversion — the engine never imports Spark); every SQL statement tagged with a check id and routed by it in tests; lookback days validated once in `sqlutil`; frozen dataclasses everywhere; five explicit statuses; pure rule functions returning findings; 34 scripted tests that need no Databricks connection.

Improved in this iteration: the duplicated spike logic was extracted into one generic `_daily_spike_rule` reused by the interactive, jobs, and pipeline rules; billing product literals are now centralized in `_BILLING_PRODUCTS` with validation instead of scattered strings.

Known remaining debts: `rule_statements()` and the engine's run order are kept in sync by hand; threshold tuning per workspace is still code edits; no linting or type-checking CI beyond the test suite.

## Environment constraints (why some rules cannot fire here)

- Free Edition workspace: several system tables returned DELTA_SHARING_PROVISIONING_STATE_NOT_ACTIVE during the coverage probe; the warehouse inventory became readable later and `warehouse_no_auto_stop` evaluated real data.
- No classic cluster inventory rows; one job with one run; no pipeline billing. The rules correctly returned `not_fired`/`insufficient_data` rather than false zeros.

## Prioritized next steps

1. Warehouse idle-window calculation on `system.compute.warehouse_events` — the rule exists and waits for it.
2. Cluster idle timestamps for `classic_cluster_idle`.
3. DBU-per-GB efficiency rule with a 30-day baseline, joined to Unity Catalog lineage.
4. Policy-as-code: move thresholds and policies to a YAML/JSON file loaded at runtime.
5. Human-in-the-loop: Slack/Teams approval cards routed by UC tags; DAB/Terraform PR generation for approved changes.
6. Real-time prevention: a Databricks App that watches running workloads and can ask a human to stop a runaway.

## AI-assisted note

The code, tests, notebooks, dashboard, and this document were developed with AI assistance (Databricks Genie Code), reviewed and validated live in this workspace: 34 unit tests passing, notebooks 01–04 executed, and the 2026-12-20 detection run producing the 18-finding report summarized above.
