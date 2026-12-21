"""Turn probe facts into workload decisions.

A successful count of zero means the query ran and returned no rows.
A failed query leaves the count unknown. Those two outcomes are different
statuses and neither one is a cost of zero.
"""

from __future__ import annotations

from cost_guard import statuses
from cost_guard.catalog import CHARTER_WORKLOADS, TABLES
from cost_guard.models import ProbeFacts, ReportRow, TableFact

SQL_SEED = "notebooks/seeds/02_sql_touch.sql"
JOB_SEED = "notebooks/seeds/01_job_touch.py"
PIPELINE_SEED = "notebooks/seeds/03_pipeline_ui.py"

_KNOWN_PRODUCTS = {"INTERACTIVE", "JOBS", "SQL", "DLT", "LAKEFLOW"}


def _row(
    *,
    workload: str,
    status: str,
    can_analyse: bool,
    detail: str,
    next_step: str,
    object_name: str = "",
    row_count: int | None = None,
    min_time: str | None = None,
    max_time: str | None = None,
    seed_path: str = "",
    level: str = "workload",
    check_id: str = "",
) -> ReportRow:
    return ReportRow(
        level=level,
        check_id=check_id or workload,
        workload=workload,
        object_name=object_name,
        status=status,
        can_analyse=can_analyse,
        row_count=row_count,
        min_time=min_time,
        max_time=max_time,
        detail=detail,
        next_step=next_step,
        seed_path=seed_path,
    )


def _table(facts: ProbeFacts, name: str) -> TableFact:
    fact = facts.tables.get(name)
    if fact is None:
        return TableFact(
            status=statuses.ERROR,
            sample_rows=0,
            row_count=None,
            count_capped=False,
            min_time=None,
            max_time=None,
            detail=f"{name} was not probed.",
        )
    return fact


def _product_records(facts: ProbeFacts, predicate) -> int | None:
    if facts.products is None:
        return None
    return sum(product.records for product in facts.products if predicate(product.billing_origin_product))


def _identifier_sum(facts: ProbeFacts, field: str) -> int | None:
    if facts.identifier_status != statuses.OK:
        return None
    if not facts.products:
        return 0
    values = [getattr(product, field) for product in facts.products]
    if any(value is None for value in values):
        return None
    return sum(values)


def _is_sql_product(name: str) -> bool:
    upper = name.upper()
    return upper == "SQL" or upper.startswith("SQL_") or "WAREHOUSE" in upper


def _is_pipeline_product(name: str) -> bool:
    upper = name.upper()
    return upper in {"DLT", "LAKEFLOW"} or "PIPELINE" in upper


def _usage_blocked_reason(facts: ProbeFacts) -> str | None:
    usage = _table(facts, "system.billing.usage")
    if facts.products_status == statuses.FAILED:
        return facts.products_detail or "The billing product aggregate failed."
    if usage.status in {statuses.PERMISSION_DENIED, statuses.NOT_FOUND, statuses.ERROR}:
        return usage.detail
    if usage.status == statuses.OUTSIDE_LOOKBACK:
        return usage.detail
    return None


def _outside(workload: str, facts: ProbeFacts) -> ReportRow:
    usage = _table(facts, "system.billing.usage")
    return _row(
        workload=workload,
        status=statuses.OUTSIDE_LOOKBACK,
        can_analyse=False,
        row_count=usage.row_count,
        min_time=usage.min_time,
        max_time=usage.max_time,
        detail=usage.detail,
        next_step=(
            "Increase lookback_days and re-run the probe. Rows exist outside this window. "
            "Do not treat the window as empty and do not create a seed workload yet."
        ),
    )


def assess_workloads(facts: ProbeFacts) -> list[ReportRow]:
    usage = _table(facts, "system.billing.usage")
    if usage.status == statuses.OUTSIDE_LOOKBACK:
        rows = [_outside(workload, facts) for workload in CHARTER_WORKLOADS if workload != "pricing"]
        rows.insert(1, _pricing_row(facts))
        rows.extend(_dynamic_products(facts))
        return _ordered(rows)

    billing = _billing_row(facts)
    pricing = _pricing_row(facts)
    interactive = _interactive_row(facts)
    classic = _classic_row(facts)
    notebooks = _notebook_row(facts)
    jobs = _jobs_row(facts)
    sql = _sql_row(facts)
    pipelines = _pipeline_row(facts)
    return _ordered([billing, pricing, interactive, classic, notebooks, jobs, sql, pipelines, *_dynamic_products(facts)])


def _ordered(rows: list[ReportRow]) -> list[ReportRow]:
    position = {name: index for index, name in enumerate(CHARTER_WORKLOADS)}
    return sorted(rows, key=lambda row: (position.get(row.workload, len(position)), row.workload))


def _billing_row(facts: ProbeFacts) -> ReportRow:
    usage = _table(facts, "system.billing.usage")
    record_note = ""
    if facts.record_types:
        kinds = ", ".join(f"{name}={count}" for name, count in facts.record_types)
        record_note = (
            f" Record types in the window: {kinds}. "
            "Cost views sum every record_type so a later retraction is included."
        )
    if usage.status == statuses.OK:
        return _row(
            workload="billing",
            status=statuses.ANALYZABLE,
            can_analyse=True,
            object_name=usage_name(),
            row_count=usage.row_count,
            min_time=usage.min_time,
            max_time=usage.max_time,
            detail=f"Billing usage is readable inside the lookback.{record_note}",
            next_step="Use the billing views for indicative list cost. Keep unpriced SKUs unknown.",
        )
    if usage.status == statuses.EMPTY:
        return _row(
            workload="billing",
            status=statuses.NOT_OBSERVED,
            can_analyse=False,
            object_name=usage_name(),
            row_count=0,
            detail="system.billing.usage returned no rows. This is an empty extract, not a zero-cost result.",
            next_step="Run any small notebook, job, or SQL statement, wait for billing ingestion, then probe again.",
        )
    if usage.status == statuses.PERMISSION_DENIED:
        return _row(
            workload="billing",
            status=statuses.NOT_ACCESSIBLE,
            can_analyse=False,
            object_name=usage_name(),
            detail=usage.detail,
            next_step="Request USE CATALOG and SELECT on system.billing.usage. Do not substitute zeros.",
        )
    if usage.status == statuses.NOT_FOUND:
        return _row(
            workload="billing",
            status=statuses.NOT_ACCESSIBLE,
            can_analyse=False,
            object_name=usage_name(),
            detail=usage.detail,
            next_step="Billing system tables are not visible in this workspace. Do not create a substitute usage table.",
        )
    return _row(
        workload="billing",
        status=statuses.INSUFFICIENT_DATA,
        can_analyse=False,
        object_name=usage_name(),
        detail=usage.detail,
        next_step="Fix the billing read error and re-run the probe before analysing workloads.",
    )


def usage_name() -> str:
    return "system.billing.usage"


def _pricing_row(facts: ProbeFacts) -> ReportRow:
    prices = _table(facts, "system.billing.list_prices")
    if prices.status in {statuses.PERMISSION_DENIED, statuses.NOT_FOUND, statuses.ERROR}:
        return _row(
            workload="pricing",
            status=statuses.NOT_ACCESSIBLE,
            can_analyse=False,
            object_name=prices_name(),
            detail=prices.detail,
            next_step="List price is unavailable, so every cost figure stays unknown. Do not invent a DBU rate.",
        )
    if prices.status == statuses.EMPTY:
        return _row(
            workload="pricing",
            status=statuses.NOT_OBSERVED,
            can_analyse=False,
            object_name=prices_name(),
            row_count=0,
            detail="system.billing.list_prices returned no rows.",
            next_step="Cost stays unknown until price rows are visible. Do not assign a zero rate.",
        )
    if _table(facts, "system.billing.usage").status == statuses.EMPTY:
        return _row(
            workload="pricing",
            status=statuses.PARTIAL,
            can_analyse=True,
            object_name=prices_name(),
            row_count=prices.row_count,
            min_time=prices.min_time,
            max_time=prices.max_time,
            detail="List prices are readable. There is no usage in the lookback to price.",
            next_step="Cost of usage stays unknown until usage rows exist. Do not assign a zero rate.",
        )
    if facts.unpriced_status != statuses.OK:
        return _row(
            workload="pricing",
            status=statuses.PARTIAL,
            can_analyse=True,
            object_name=prices_name(),
            row_count=prices.row_count,
            min_time=prices.min_time,
            max_time=prices.max_time,
            detail=f"List prices are readable. Unmatched SKUs were not evaluated. {facts.unpriced_detail}".strip(),
            next_step="Re-run the unpriced check before treating every SKU as priced.",
        )
    if facts.unpriced:
        names = ", ".join(f"{sku.sku_name} ({sku.usage_quantity} {sku.usage_unit})" for sku in facts.unpriced)
        return _row(
            workload="pricing",
            status=statuses.PARTIAL,
            can_analyse=True,
            object_name=prices_name(),
            row_count=prices.row_count,
            min_time=prices.min_time,
            max_time=prices.max_time,
            detail=(
                "List price matches some usage. These SKUs have no list price, so their cost is unknown: "
                f"{names}."
            ),
            next_step="Leave unmatched SKUs unpriced. Do not assign a zero rate. Estimates are list price, not invoices.",
        )
    return _row(
        workload="pricing",
        status=statuses.ANALYZABLE,
        can_analyse=True,
        object_name=prices_name(),
        row_count=prices.row_count,
        min_time=prices.min_time,
        max_time=prices.max_time,
        detail="Every usage row in the lookback matched a list price. The estimate is still indicative list price, not an invoice.",
        next_step="Use effective_list price. Keep the result labelled as indicative.",
    )


def prices_name() -> str:
    return "system.billing.list_prices"


def _interactive_row(facts: ProbeFacts) -> ReportRow:
    blocked = _usage_blocked_reason(facts)
    if blocked and _table(facts, "system.billing.usage").status != statuses.OK:
        return _blocked_workload("interactive_serverless", blocked)
    records = _product_records(facts, lambda name: name.upper() == "INTERACTIVE")
    if records is None:
        return _blocked_workload("interactive_serverless", facts.products_detail or "Interactive usage was not aggregated.")
    if records == 0:
        return _row(
            workload="interactive_serverless",
            status=statuses.NOT_OBSERVED,
            can_analyse=False,
            row_count=0,
            detail="No INTERACTIVE billing rows were returned in the lookback.",
            next_step="Open any notebook and run a cell, wait for billing ingestion, then probe again.",
            seed_path="notebooks/seeds/04_notebook_touch.py",
        )
    serverless_note = ""
    if facts.serverless_status == statuses.OK:
        serverless = sum(product.serverless_records or 0 for product in facts.products or [] if product.billing_origin_product.upper() == "INTERACTIVE")
        serverless_note = f" Serverless flag covered {serverless} of {records} interactive records."
    return _row(
        workload="interactive_serverless",
        status=statuses.ANALYZABLE,
        can_analyse=True,
        row_count=records,
        detail=f"Interactive billing rows are present.{serverless_note} This is serverless notebook consumption when cluster_id is empty.",
        next_step="Analyse interactive DBU from billing. Do not treat it as classic cluster idle time.",
    )


def _classic_row(facts: ProbeFacts) -> ReportRow:
    clusters = _table(facts, "system.compute.clusters")
    cluster_ids = _identifier_sum(facts, "records_with_cluster_id")
    table_has_rows = clusters.status == statuses.OK and (clusters.row_count or 0) > 0
    if table_has_rows or (cluster_ids or 0) > 0:
        return _row(
            workload="classic_interactive_cluster",
            status=statuses.PARTIAL,
            can_analyse=True,
            object_name="system.compute.clusters",
            row_count=clusters.row_count if clusters.row_count is not None else cluster_ids,
            detail=(
                "Classic cluster telemetry is present. This probe only proves the rows exist. "
                "It does not prove an idle-duration field."
            ),
            next_step=(
                "Do not terminate anything from this probe. Map a validated activity timestamp "
                "before writing an idle rule, and keep remediation in dry-run."
            ),
        )
    if facts.identifier_status != statuses.OK and clusters.status in {statuses.NOT_FOUND, statuses.PERMISSION_DENIED, statuses.ERROR, statuses.EMPTY}:
        return _row(
            workload="classic_interactive_cluster",
            status=statuses.INSUFFICIENT_DATA,
            can_analyse=False,
            object_name="system.compute.clusters",
            detail=(
                "cluster_id was not validated, and system.compute.clusters did not yield readable rows. "
                f"Table status: {clusters.status}. {clusters.detail}"
            ),
            next_step="Do not treat cluster_id as zero. Validate the identifier field and the clusters table before any idle rule.",
        )
    if clusters.status == statuses.PERMISSION_DENIED:
        return _row(
            workload="classic_interactive_cluster",
            status=statuses.NOT_ACCESSIBLE,
            can_analyse=False,
            object_name="system.compute.clusters",
            detail=clusters.detail,
            next_step="Request SELECT on system.compute.clusters. Do not build a termination workflow until the table is readable.",
        )
    return _row(
        workload="classic_interactive_cluster",
        status=statuses.NOT_OBSERVED,
        can_analyse=False,
        object_name="system.compute.clusters",
        row_count=0 if cluster_ids == 0 else clusters.row_count,
        detail=(
            "No classic cluster identifier was populated and system.compute.clusters has no readable rows. "
            "Serverless interactive usage, when present, is a different workload."
        ),
        next_step=(
            "Do not create a cluster-termination workflow in this workspace. Classic all-purpose clusters "
            "are often unavailable on Free Edition. Idle termination stays out of scope until a non-production "
            "classic cluster and an activity timestamp both exist."
        ),
    )


def _notebook_row(facts: ProbeFacts) -> ReportRow:
    notebook_ids = _identifier_sum(facts, "records_with_notebook_id")
    interactive = _product_records(facts, lambda name: name.upper() == "INTERACTIVE")
    if notebook_ids is None:
        return _row(
            workload="notebooks",
            status=statuses.INSUFFICIENT_DATA,
            can_analyse=False,
            detail="notebook_id was not validated. Missing identifiers are not counted as zero.",
            next_step="Re-run after usage_metadata.notebook_id resolves. Notebook signals share interactive billing.",
        )
    if notebook_ids > 0:
        return _row(
            workload="notebooks",
            status=statuses.ANALYZABLE,
            can_analyse=True,
            row_count=notebook_ids,
            detail="Billing rows carry notebook_id. Notebook analysis reuses interactive compute and does not need a separate execution agent.",
            next_step="Attribute notebook consumption from usage_metadata.notebook_id and notebook_path when that field resolves.",
        )
    if interactive:
        return _row(
            workload="notebooks",
            status=statuses.PARTIAL,
            can_analyse=True,
            row_count=0,
            detail="Interactive billing exists and notebook_id was null on every row in the lookback.",
            next_step="Analyse the interactive DBU. Do not invent a notebook path.",
        )
    return _row(
        workload="notebooks",
        status=statuses.NOT_OBSERVED,
        can_analyse=False,
        row_count=0,
        detail="No notebook_id was present in the lookback.",
        next_step="Run a notebook cell and wait for billing ingestion, then probe again.",
        seed_path="notebooks/seeds/04_notebook_touch.py",
    )


def _jobs_row(facts: ProbeFacts) -> ReportRow:
    timeline = _table(facts, "system.lakeflow.job_run_timeline")
    job_records = _product_records(facts, lambda name: name.upper() == "JOBS")
    timeline_rows = timeline.status == statuses.OK and (timeline.row_count or 0) > 0
    if job_records is None and not timeline_rows:
        return _blocked_workload("jobs", facts.products_detail or _table(facts, "system.billing.usage").detail)
    if (job_records or 0) > 0 and timeline_rows:
        return _row(
            workload="jobs",
            status=statuses.ANALYZABLE,
            can_analyse=True,
            object_name="system.lakeflow.job_run_timeline",
            row_count=job_records,
            detail="Job billing and job run timeline both have rows. Retry and duration rules can be designed against the timeline.",
            next_step="Keep job remediation out of the POC. Use the timeline for failures and duration, and billing for DBU.",
        )
    if (job_records or 0) > 0 and timeline.status == statuses.NOT_FOUND:
        return _row(
            workload="jobs",
            status=statuses.PARTIAL,
            can_analyse=True,
            object_name="system.billing.usage",
            row_count=job_records,
            detail=(
                "Job billing is present, including job_id when the identifier probe succeeded. "
                "system.lakeflow.job_run_timeline is not visible, so retries and duration cannot be analysed."
            ),
            next_step=(
                "Do not create another job to invent a timeline table. Analyse job DBU from billing. "
                "Duration and retry rules stay blocked until the Lakeflow timeline exists. "
                "A missing timeline is not zero failures."
            ),
        )
    if (job_records or 0) > 0 and timeline.status == statuses.EMPTY:
        return _row(
            workload="jobs",
            status=statuses.PARTIAL,
            can_analyse=True,
            object_name="system.lakeflow.job_run_timeline",
            row_count=job_records,
            detail="Job billing has rows and the run timeline table is readable but empty.",
            next_step=(
                "A seed job is optional. Run the existing job once and re-check the timeline. "
                "Do not treat the empty timeline as zero failures."
            ),
            seed_path=JOB_SEED,
        )
    if (job_records or 0) == 0 and timeline_rows:
        return _row(
            workload="jobs",
            status=statuses.PARTIAL,
            can_analyse=True,
            object_name="system.lakeflow.job_run_timeline",
            row_count=timeline.row_count,
            detail="Job run timeline has rows. Job billing in this lookback does not.",
            next_step="Analyse run history. Cost for those runs is unknown until billing usage lands in the window.",
        )
    if timeline.status == statuses.PERMISSION_DENIED and (job_records or 0) == 0:
        return _row(
            workload="jobs",
            status=statuses.NOT_ACCESSIBLE,
            can_analyse=False,
            object_name="system.lakeflow.job_run_timeline",
            detail=f"No job billing was in the lookback. The run timeline is not readable. {timeline.detail}",
            next_step=(
                "Request SELECT on system.lakeflow.job_run_timeline. "
                "A seed job can still create billing usage, and it will not create the timeline table."
            ),
            seed_path=JOB_SEED,
        )
    if timeline.status == statuses.NOT_FOUND:
        return _row(
            workload="jobs",
            status=statuses.NOT_OBSERVED,
            can_analyse=False,
            object_name="system.lakeflow.job_run_timeline",
            row_count=0,
            detail="No job billing in the lookback, and the job run timeline is not visible.",
            next_step=(
                "Create one small job from notebooks/seeds/01_job_touch.py and run it once. "
                "That tests job billing. It does not create Lakeflow system tables if this edition does not expose them."
            ),
            seed_path=JOB_SEED,
        )
    return _row(
        workload="jobs",
        status=statuses.NOT_OBSERVED,
        can_analyse=False,
        object_name="system.lakeflow.job_run_timeline",
        row_count=0,
        detail="No job billing or job timeline rows were observed in the lookback.",
        next_step="Create one small job from the seed notebook, run it once, wait for ingestion, and probe again.",
        seed_path=JOB_SEED,
    )


def _sql_row(facts: ProbeFacts) -> ReportRow:
    warehouses = _table(facts, "system.compute.warehouses")
    events = _table(facts, "system.compute.warehouse_events")
    history = _table(facts, "system.query.history")
    warehouse_ids = _identifier_sum(facts, "records_with_warehouse_id")
    sql_records = _product_records(facts, _is_sql_product)
    sources = (
        ("system.compute.warehouses", warehouses),
        ("system.compute.warehouse_events", events),
        ("system.query.history", history),
    )
    readable = [name for name, fact in sources if fact.status == statuses.OK and (fact.row_count or 0) > 0]
    if readable or (warehouse_ids or 0) > 0 or (sql_records or 0) > 0:
        missing = [name for name, fact in sources if fact.status in {statuses.NOT_FOUND, statuses.PERMISSION_DENIED, statuses.EMPTY, statuses.ERROR}]
        status = statuses.ANALYZABLE if not missing else statuses.PARTIAL
        return _row(
            workload="sql_warehouse",
            status=status,
            can_analyse=True,
            object_name=", ".join(readable) if readable else "system.billing.usage",
            row_count=sql_records if sql_records is not None else warehouse_ids,
            detail=(
                "SQL evidence is present in "
                + ", ".join(readable or ["billing identifiers"])
                + (f". Still unavailable: {', '.join(missing)}." if missing else ".")
            ),
            next_step=(
                "Analyse the sources that returned rows. Idle and query-efficiency rules need warehouse events "
                "and query history; leave those rules unbuilt while their tables are missing."
            ),
        )
    if facts.identifier_status != statuses.OK and all(fact.status in {statuses.NOT_FOUND, statuses.PERMISSION_DENIED, statuses.ERROR} for _, fact in sources):
        return _row(
            workload="sql_warehouse",
            status=statuses.INSUFFICIENT_DATA,
            can_analyse=False,
            detail="Warehouse identifiers and SQL system tables were not validated.",
            next_step="Do not treat SQL usage as zero. Restore SELECT on the SQL system tables or billing identifiers and probe again.",
        )
    tables_missing = all(fact.status == statuses.NOT_FOUND for _, fact in sources)
    return _row(
        workload="sql_warehouse",
        status=statuses.NOT_OBSERVED if not tables_missing else "not_accessible",
        can_analyse=False,
        object_name="system.query.history",
        row_count=0 if warehouse_ids == 0 or sql_records == 0 else None,
        detail=(
            "No SQL billing product or warehouse_id was present, and the SQL system tables did not return rows."
            if not tables_missing
            else "SQL warehouse, warehouse event, and query history tables are not visible, and billing has no warehouse_id."
        ),
        next_step=(
            "If the UI can create a serverless SQL warehouse, run notebooks/seeds/02_sql_touch.sql in that warehouse "
            "and probe again. A new SQL billing product means warehouse spend can be seen. Query history and "
            "warehouse-event rules stay blocked until those system tables exist. If the UI has no SQL warehouse, "
            "record a platform limitation. Missing rows are not a zero-cost result."
        ),
        seed_path=SQL_SEED,
    )


def _pipeline_row(facts: ProbeFacts) -> ReportRow:
    timeline = _table(facts, "system.lakeflow.pipeline_update_timeline")
    pipeline_ids = _identifier_sum(facts, "records_with_pipeline_id")
    pipeline_records = _product_records(facts, _is_pipeline_product)
    timeline_rows = timeline.status == statuses.OK and (timeline.row_count or 0) > 0
    if timeline_rows or (pipeline_ids or 0) > 0 or (pipeline_records or 0) > 0:
        return _row(
            workload="lakeflow_pipelines",
            status=statuses.ANALYZABLE if timeline_rows else "partial",
            can_analyse=True,
            object_name="system.lakeflow.pipeline_update_timeline",
            row_count=pipeline_records if pipeline_records is not None else pipeline_ids,
            detail=(
                "Pipeline telemetry is present."
                if timeline_rows
                else "Pipeline billing or pipeline ids are present, and the update timeline did not return rows."
            ),
            next_step=(
                "Pipeline coverage stays advisory. Do not recommend a mode change without a freshness SLA. "
                "Do not infer throughput from storage billing."
            ),
        )
    if timeline.status == statuses.NOT_FOUND and (pipeline_ids in {None, 0}) and (pipeline_records in {None, 0}):
        return _row(
            workload="lakeflow_pipelines",
            status=statuses.NOT_ACCESSIBLE,
            can_analyse=False,
            object_name="system.lakeflow.pipeline_update_timeline",
            detail="The pipeline update timeline is not visible, and billing has no pipeline identifier in the lookback.",
            next_step=(
                "Do not create a pipeline workflow yet. A pipeline run only helps after Lakeflow system tables are visible. "
                "Ask an administrator to confirm Lakeflow Declarative Pipelines and the system table, then probe again. "
                "Missing pipeline rows are not zero throughput."
            ),
        )
    if timeline.status == statuses.PERMISSION_DENIED:
        return _row(
            workload="lakeflow_pipelines",
            status=statuses.NOT_ACCESSIBLE,
            can_analyse=False,
            object_name="system.lakeflow.pipeline_update_timeline",
            detail=timeline.detail,
            next_step="Request SELECT on the pipeline timeline. Do not seed a pipeline until the table is readable.",
        )
    return _row(
        workload="lakeflow_pipelines",
        status=statuses.NOT_OBSERVED,
        can_analyse=False,
        object_name="system.lakeflow.pipeline_update_timeline",
        row_count=0,
        detail="The pipeline timeline is readable and empty, and billing has no pipeline identifier in the lookback.",
        next_step=(
            "If the Pipelines UI is available, create one small pipeline and run it once, then probe again. "
            "See notebooks/seeds/03_pipeline_ui.py. Do not infer pipeline behaviour from storage billing."
        ),
        seed_path=PIPELINE_SEED,
    )


def _dynamic_products(facts: ProbeFacts) -> list[ReportRow]:
    if not facts.products:
        return []
    rows = []
    for product in facts.products:
        name = product.billing_origin_product.upper()
        if name in _KNOWN_PRODUCTS or _is_sql_product(name) or _is_pipeline_product(name):
            continue
        extra = ""
        if any(token in name for token in ("FREE", "GENIE")):
            extra = " If a related SKU is unpriced, its cost stays unknown."
        rows.append(
            _row(
                workload=f"billing_product_{name.lower()}",
                status=statuses.INFORMATIONAL,
                can_analyse=False,
                row_count=product.records,
                min_time=product.min_usage_date,
                max_time=product.max_usage_date,
                detail=(
                    f"billing_origin_product {product.billing_origin_product} has {product.records} rows "
                    f"and usage_quantity {product.usage_quantity}.{extra} No detector in this POC."
                ),
                next_step="Keep the product visible in billing analysis. Do not force it into an idle or efficiency rule.",
            )
        )
    return rows


def _blocked_workload(workload: str, detail: str) -> ReportRow:
    return _row(
        workload=workload,
        status=statuses.INSUFFICIENT_DATA,
        can_analyse=False,
        detail=detail or "Required billing telemetry was not read.",
        next_step="Restore the failed read and probe again. Do not treat the missing extract as zero usage.",
    )


def evidence_rows(facts: ProbeFacts) -> list[ReportRow]:
    rows = [
        _row(
            level="evidence",
            check_id="session",
            workload="session",
            object_name="current_catalog",
            status=statuses.OK if facts.session_status == statuses.OK else facts.session_status,
            can_analyse=False,
            detail=facts.session_detail,
            next_step="Confirm this identity is the one that should run Cost Guard.",
        ),
        _row(
            level="evidence",
            check_id="inventory",
            workload="inventory",
            object_name="system.information_schema",
            status=facts.inventory_status,
            can_analyse=False,
            detail=facts.inventory_detail,
            next_step=(
                "Table visibility came from information_schema."
                if facts.inventory_status == statuses.OK
                else "information_schema was not readable. Each table was probed directly."
            ),
        ),
    ]
    for spec in TABLES:
        fact = _table(facts, spec.name)
        rows.append(
            _row(
                level="evidence",
                check_id=f"table:{spec.name}",
                workload=spec.workload,
                object_name=spec.name,
                status=_evidence_status(fact, spec.required),
                can_analyse=False,
                row_count=fact.row_count,
                min_time=fact.min_time,
                max_time=fact.max_time,
                detail=f"{spec.purpose} {fact.detail}".strip(),
                next_step=_evidence_next_step(fact, spec.required),
            )
        )
    return rows


def _evidence_status(fact: TableFact, required: bool) -> str:
    if fact.status == statuses.NOT_FOUND and not required:
        return statuses.OPTIONAL_NOT_PRESENT
    return fact.status


def _evidence_next_step(fact: TableFact, required: bool) -> str:
    if fact.status == statuses.OK:
        return "Readable. Freshness is included when a validated time column was used."
    if fact.status == statuses.EMPTY:
        return "The table is readable and returned no rows. That is an empty source, not zero waste."
    if fact.status == statuses.OUTSIDE_LOOKBACK:
        return "Widen the lookback before calling this source absent."
    if fact.status == statuses.NOT_FOUND and required:
        return "Platform table is not visible. Do not create it. Keep detectors that need it unbuilt."
    if fact.status == statuses.NOT_FOUND and not required:
        return "No action. This table is optional for the POC."
    if fact.status == statuses.PERMISSION_DENIED:
        return "Request the minimum SELECT privilege. Do not replace the table with zeros."
    return "Read the error, fix access or the statement, and probe again."
