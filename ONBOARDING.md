# Cost Guard - Onboarding and Presentation Guide

How to walk someone completely new through this repo, in about ten minutes.

## Idea

> Cost Guard is a zero-dependency Python package that drops into any Databricks workspace, discovers which cost telemetry actually exists there, and reports findings honestly. It never guesses: a failed read is `not_evaluated`, never zero.

Two claims to make up front:

- **No assumptions about the environment.** It lists the system tables dynamically and probes each one before making any claim.
- **No destructive power.** Remediation is dry-run and advisory by default; the only terminate policy has an empty allowlist.

## The four phases (each maps to one notebook and one module)

### Phase 0 — Discovery and access checks (`notebooks/01_workspace_coverage` → `cost_guard/coverage/`)

The newcomer's first question is usually "does this assume a specific environment?" Show them it does not:

1. `run_coverage` queries `system.information_schema` and lists the system tables that exist **in this workspace**.
2. It probes each table: a sample read, a row count, and the time window of its rows.
3. Every outcome is recorded with a reason: `analyzable`, `partial`, `not_accessible`, `not_observed`, `outside_lookback`, `insufficient_data`, or `informational`.
4. The result lands in `cost_guard.coverage_report_v1` — a map of "what can I even see here" before any cost claim is made.

Talking point: in this Free Edition workspace the probe classified four tables as blocked with `DELTA_SHARING_PROVISIONING_STATE_NOT_ACTIVE`, and the pipeline kept going — one blocked table never aborts the run.

### Phase 1 — Billing ground truth (`notebooks/02_billing_views` and `03_billing_analysis` → `cost_guard/billing/`)

- Priced usage is matched to list prices on cloud, SKU name, usage unit, and price validity window; overlaps collapse to one match.
- Unpriced SKUs are **not** given an invented rate — they land in `cost_guard.vw_billing_unpriced_usage` with their quantity and an explicit "unknown" cost.
- Live numbers from this workspace (30-day lookback): about $5.15 estimated list cost, one $3.47 spike day (Dec 16), and 22 DBU of unpriced Genie usage across 31 records.

### Phase 2 — Detection (`notebooks/04_detection` → `cost_guard/detection/`)

Fourteen rules across the data-engineering workloads: jobs (failed runs, retry loops, duration outliers, DBU spikes), SQL (expensive queries, scan-heavy queries), warehouses (auto-stop, idle windows), clusters (auto-termination, idle), interactive serverless (daily spikes, untagged notebooks), and pricing (unpriced SKUs).

Three things to show a newcomer:

- Every finding has an explicit status: `fired`, `not_fired`, `not_evaluated`, `insufficient_data`, or `not_observed`.
- Spike rules compare a day against the workspace's **own median active day** — not hardcoded dollar amounts.
- All thresholds live in one frozen `Thresholds` dataclass; one place to tune the engine.

### Phase 3 — Remediation (`notebooks/04_detection`, last cells → `cost_guard/remediation/`)

A finding is evidence, not permission. Policies decide: advisory by default, one dry-run terminate policy with an empty allowlist. Every planned or blocked action is written to an audit trail. Nothing is stopped by this notebook.

## The 10-minute demo flow

1. Open `notebooks/01_workspace_coverage`, run top to bottom — show the coverage table and the classified failures.
2. Open `notebooks/03_billing_analysis` — the daily cost line, cost by product, unpriced SKUs.
3. Open `notebooks/04_detection` — the findings text (statuses for every rule), the findings table, the dry-run plan, the audit rows.
4. Open `Cost Guard Findings.lvdash.json` in the AI/BI dashboard editor — counters, findings by rule and severity, the cost trend, and coverage on one screen.

Set the `lookback_days` widget (default 30) before running notebooks 01 and 03.

## Repo map

- `cost_guard/` — the package (stdlib only, no third-party dependencies)
  - `coverage/` — discovery and probing
  - `billing/` — priced and unpriced usage views
  - `detection/` — rules and engine
  - `remediation/` — policies, planner, audit
- `notebooks/` — 01 coverage, 02 views, 03 analysis, 04 detection, plus `seeds/` for generating telemetry
- `tests/` — 34 tests against a scripted executor, no Databricks connection needed
- `Cost Guard Findings.lvdash.json` — the dashboard
- `SOLUTION_STATUS.md` — vision-vs-build alignment and roadmap

## Running the tests

From this folder with Python 3.11+:

```bash
python -m pip install pytest
python -m pytest
```

On a Databricks workspace mount, use `PYTHONDONTWRITEBYTECODE=1 python -m pytest -p no:cacheprovider` (the mount rejects `__pycache__` directories).

## FAQ for the newcomer

- **Does it work in a brand-new workspace?** Yes — that is Phase 0's whole job. Inventory first, probes second, detection only against confirmed telemetry.
- **Can a failed read silently look like zero waste?** No. Statuses distinguish "no waste found" from "could not look".
- **Can it delete or stop anything?** No. Dry-run only; the terminate path is allowlisted and even then it only plans.
- **Is the estimated cost an invoice?** No. It is effective list price; unpriced SKUs are labeled unknown.
