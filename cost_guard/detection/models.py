"""Detection finding models. Stdlib only, so a Free Edition notebook can import them."""

from __future__ import annotations

from dataclasses import dataclass


FIRED = "fired"
NOT_FIRED = "not_fired"
NOT_EVALUATED = "not_evaluated"
INSUFFICIENT_DATA = "insufficient_data"


@dataclass(frozen=True)
class Finding:
    rule_id: str
    workload: str
    resource: str
    status: str  # fired | not_fired | not_evaluated | insufficient_data
    severity: str  # high | medium | low | none | unknown
    evidence: str
    estimated_impact: str
    recommended_action: str
    detail: str
    next_step: str

    def as_dict(self) -> dict[str, str]:
        return {
            "rule_id": self.rule_id,
            "workload": self.workload,
            "resource": self.resource,
            "status": self.status,
            "severity": self.severity,
            "evidence": self.evidence,
            "estimated_impact": self.estimated_impact,
            "recommended_action": self.recommended_action,
            "detail": self.detail,
            "next_step": self.next_step,
        }


@dataclass(frozen=True)
class DetectionReport:
    lookback_days: int
    generated_at: str
    findings: list[Finding]

    @property
    def fired(self) -> list[Finding]:
        return [finding for finding in self.findings if finding.status == FIRED]

    def as_dicts(self) -> list[dict[str, str]]:
        return [finding.as_dict() for finding in self.findings]
