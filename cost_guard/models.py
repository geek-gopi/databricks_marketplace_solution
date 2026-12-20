"""Coverage report models. Stdlib only, so a Free Edition notebook can import them."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TableFact:
    status: str
    sample_rows: int
    row_count: int | None
    count_capped: bool
    min_time: str | None
    max_time: str | None
    detail: str


@dataclass(frozen=True)
class ProductUsage:
    billing_origin_product: str
    records: int
    usage_quantity: str
    records_with_cluster_id: int | None = None
    records_with_warehouse_id: int | None = None
    records_with_job_id: int | None = None
    records_with_job_run_id: int | None = None
    records_with_notebook_id: int | None = None
    records_with_pipeline_id: int | None = None
    serverless_records: int | None = None
    min_usage_date: str | None = None
    max_usage_date: str | None = None


@dataclass(frozen=True)
class UnpricedSku:
    sku_name: str
    usage_unit: str
    records: int
    usage_quantity: str


@dataclass(frozen=True)
class ProbeFacts:
    lookback_days: int
    session_status: str
    session_detail: str
    inventory_status: str
    inventory_detail: str
    tables: dict[str, TableFact]
    products_status: str
    products: list[ProductUsage] | None
    products_detail: str
    identifier_status: str
    serverless_status: str
    unpriced_status: str
    unpriced: list[UnpricedSku] | None
    unpriced_detail: str
    record_types_status: str
    record_types: list[tuple[str, int]] | None


@dataclass(frozen=True)
class ReportRow:
    level: str
    check_id: str
    workload: str
    object_name: str
    status: str
    can_analyse: bool
    row_count: int | None
    min_time: str | None
    max_time: str | None
    detail: str
    next_step: str
    seed_path: str = ""

    def as_dict(self) -> dict[str, str]:
        return {
            "level": self.level,
            "check_id": self.check_id,
            "workload": self.workload,
            "object_name": self.object_name,
            "status": self.status,
            "can_analyse": "true" if self.can_analyse else "false",
            "row_count": "" if self.row_count is None else str(self.row_count),
            "min_time": self.min_time or "",
            "max_time": self.max_time or "",
            "detail": self.detail,
            "next_step": self.next_step,
            "seed_path": self.seed_path,
        }


@dataclass(frozen=True)
class CoverageReport:
    lookback_days: int
    generated_at: str
    rows: list[ReportRow]

    @property
    def workloads(self) -> list[ReportRow]:
        return [row for row in self.rows if row.level == "workload"]

    @property
    def evidence(self) -> list[ReportRow]:
        return [row for row in self.rows if row.level == "evidence"]

    def as_dicts(self) -> list[dict[str, str]]:
        return [row.as_dict() for row in self.rows]
