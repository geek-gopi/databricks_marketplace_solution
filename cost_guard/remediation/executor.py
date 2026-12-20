"""Plan remediation for fired findings. No destructive API is called.

The only automated action the POC could take is terminating an idle,
explicitly allowlisted classic interactive cluster, and the only reachable
mode is dry-run. Every other finding yields an advisory or a block with a
reason. Only fired findings reach this planner at all.
"""

from __future__ import annotations

from dataclasses import dataclass

from cost_guard.detection.models import DetectionReport
from cost_guard.remediation.policy import Policy, default_policies


@dataclass(frozen=True)
class PlannedAction:
    finding_rule_id: str
    resource: str
    action: str  # review | terminate
    mode: str  # dry_run | execute
    status: str  # advisory | planned_dry_run | blocked_* | no_policy
    reason: str

    def as_dict(self) -> dict[str, str]:
        return {
            "finding_rule_id": self.finding_rule_id,
            "resource": self.resource,
            "action": self.action,
            "mode": self.mode,
            "status": self.status,
            "reason": self.reason,
        }


def plan_actions(report: DetectionReport, policies: tuple[Policy, ...] | None = None) -> list[PlannedAction]:
    active = policies if policies is not None else default_policies()
    actions: list[PlannedAction] = []
    for finding in report.fired:
        policy = _match(active, finding.rule_id)
        if policy is None:
            actions.append(
                PlannedAction(
                    finding.rule_id,
                    finding.resource,
                    "review",
                    "dry_run",
                    "no_policy",
                    "No policy matches this rule, so no action is planned.",
                )
            )
            continue
        if policy.action == "review":
            actions.append(
                PlannedAction(
                    finding.rule_id,
                    finding.resource,
                    "review",
                    "dry_run",
                    "advisory",
                    f"Policy {policy.id} is advisory. A human reviews the evidence.",
                )
            )
            continue
        if not policy.allowlist or finding.resource not in policy.allowlist:
            actions.append(
                PlannedAction(
                    finding.rule_id,
                    finding.resource,
                    "terminate",
                    policy.mode,
                    "blocked_not_allowlisted",
                    "The resource is not in the policy allowlist. Untargeted termination is refused.",
                )
            )
            continue
        if policy.mode != "dry_run":
            actions.append(
                PlannedAction(
                    finding.rule_id,
                    finding.resource,
                    "terminate",
                    "execute",
                    "blocked_execution_disabled",
                    "Execute mode is disabled in this POC. Termination stays dry-run.",
                )
            )
            continue
        actions.append(
            PlannedAction(
                finding.rule_id,
                finding.resource,
                "terminate",
                "dry_run",
                "planned_dry_run",
                "Dry run: the termination would proceed only after a second safety validation. No API call was made.",
            )
        )
    return actions


def _match(policies: tuple[Policy, ...], rule_id: str) -> Policy | None:
    for policy in policies:
        if policy.enabled and policy.rule_id == rule_id:
            return policy
    return None
