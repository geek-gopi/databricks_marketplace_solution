from cost_guard.models import ProbeFacts, TableFact


def table(
    status: str = "not_found",
    *,
    row_count: int | None = None,
    detail: str | None = None,
    min_time: str | None = None,
    max_time: str | None = None,
) -> TableFact:
    sample = 1 if status in {"ok", "outside_lookback"} else 0
    return TableFact(
        status=status,
        sample_rows=sample,
        row_count=row_count,
        count_capped=False,
        min_time=min_time,
        max_time=max_time,
        detail=detail or status,
    )


def facts(**overrides) -> ProbeFacts:
    base = ProbeFacts(
        lookback_days=30,
        session_status="ok",
        session_detail="current_user=tester; current_catalog=main",
        inventory_status="ok",
        inventory_detail="inventory",
        tables={
            "system.billing.usage": table("ok", row_count=10, min_time="2026-12-01", max_time="2026-12-16"),
            "system.billing.list_prices": table("ok", row_count=100),
            "system.billing.account_prices": table("not_found"),
            "system.compute.clusters": table("not_found"),
            "system.compute.warehouses": table("not_found"),
            "system.compute.warehouse_events": table("not_found"),
            "system.query.history": table("not_found"),
            "system.lakeflow.job_run_timeline": table("not_found"),
            "system.lakeflow.job_task_run_timeline": table("not_found"),
            "system.lakeflow.pipeline_update_timeline": table("not_found"),
        },
        products_status="ok",
        products=[],
        products_detail="",
        identifier_status="ok",
        serverless_status="ok",
        unpriced_status="ok",
        unpriced=[],
        unpriced_detail="",
        record_types_status="ok",
        record_types=[("ORIGINAL", 10)],
    )
    data = base.__dict__.copy()
    data.update(overrides)
    return ProbeFacts(**data)
