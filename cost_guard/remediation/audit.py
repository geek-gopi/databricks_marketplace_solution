"""Audit records for planned remediation. The POC executes nothing.

Every planned or blocked action is recorded with its reason so a later
live mode inherits a full audit trail.
"""

from __future__ import annotations

from dataclasses import dataclass

from cost_guard.remediation.executor import PlannedAction


@dataclass(frozen=True)
class AuditRecord:
    audit_id: str
    finding_rule_id: str
    resource: str
    action: str
    mode: str
    result: str
    reason: str
    recorded_at: str

    def as_dict(self) -> dict[str, str]:
        return {
            "audit_id": self.audit_id,
            "finding_rule_id": self.finding_rule_id,
            "resource": self.resource,
            "action": self.action,
            "mode": self.mode,
            "result": self.result,
            "reason": self.reason,
            "recorded_at": self.recorded_at,
        }


def audit_rows(actions: list[PlannedAction], *, generated_at: str) -> list[AuditRecord]:
    return [
        AuditRecord(
            audit_id=f"audit-{index}",
            finding_rule_id=action.finding_rule_id,
            resource=action.resource,
            action=action.action,
            mode=action.mode,
            result=action.status,
            reason=action.reason,
            recorded_at=generated_at,
        )
        for index, action in enumerate(actions)
    ]
