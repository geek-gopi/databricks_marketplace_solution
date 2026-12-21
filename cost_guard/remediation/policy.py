"""Policies that decide whether a fired finding may produce an action.

Detection and action are separate. A rule firing is evidence, not a
permission. Dry-run is the only mode this POC can reach, and the single
terminate policy targets classic interactive clusters that are
explicitly allowlisted.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Policy:
    id: str
    rule_id: str
    enabled: bool = True
    action: str = "review"  # review | terminate
    mode: str = "dry_run"  # dry_run | execute
    allowlist: tuple[str, ...] = ()

    def validate(self) -> "Policy":
        if self.action not in {"review", "terminate"}:
            raise ValueError(f"Unknown action for policy {self.id}: {self.action}")
        if self.mode not in {"dry_run", "execute"}:
            raise ValueError(f"Unknown mode for policy {self.id}: {self.mode}")
        return self


def default_policies() -> tuple[Policy, ...]:
    """Advisory everywhere; the only terminate policy is dry-run and empty-allowlist by default."""
    return (
        Policy(id="review-job-failed-runs", rule_id="job_failed_runs").validate(),
        Policy(id="review-job-retry-pattern", rule_id="job_retry_pattern").validate(),
        Policy(id="review-job-duration-outlier", rule_id="job_duration_outlier").validate(),
        Policy(id="review-expensive-sql", rule_id="sql_expensive_queries").validate(),
        Policy(id="review-interactive-spike", rule_id="interactive_daily_spike").validate(),
        Policy(id="track-unpriced-skus", rule_id="unpriced_sku_usage").validate(),
        Policy(id="tag-interactive-usage", rule_id="untagged_interactive_usage").validate(),
        Policy(
            id="terminate-idle-classic-cluster",
            rule_id="classic_cluster_idle",
            action="terminate",
            mode="dry_run",
            allowlist=(),
        ).validate(),
        Policy(id="review-warehouse-idle", rule_id="warehouse_idle").validate(),
        Policy(id="review-job-dbu-spike", rule_id="job_dbu_spike").validate(),
        Policy(id="review-pipeline-spike", rule_id="pipeline_daily_spike").validate(),
        Policy(id="review-cluster-no-auto-term", rule_id="cluster_no_auto_termination").validate(),
        Policy(id="review-warehouse-no-auto-stop", rule_id="warehouse_no_auto_stop").validate(),
        Policy(id="review-scan-heavy-sql", rule_id="sql_scan_heavy_queries").validate(),
    )
