"""Run the detection rules and turn telemetry rows into findings.

A rule only fires on evidence. A failed read, an empty source, or a
sample below the minimum produces not_evaluated / not_fired /
insufficient_data. None of those outcomes is an impact of zero.

The rules live in cost_guard.detection.rules as self-contained plug-ins
in the RULES registry; this module only orchestrates the run.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone

from cost_guard.detection.models import DetectionReport, Finding, Thresholds
from cost_guard.detection.rules import RULES, PresenceRule, Rule
from cost_guard.sqlutil import SqlExecutor, validated_lookback_days

__all__ = [
    "PresenceRule",
    "RULES",
    "Rule",
    "SqlExecutor",
    "Thresholds",
    "run_detection",
]


def run_detection(
    executor: SqlExecutor,
    *,
    lookback_days: int = 30,
    thresholds: Thresholds | None = None,
    clock: Callable[[], datetime] | None = None,
) -> DetectionReport:
    days = validated_lookback_days(lookback_days)
    resolved = thresholds or Thresholds()
    generated_at = (clock or (lambda: datetime.now(timezone.utc)))()
    findings: list[Finding] = []
    for rule in RULES:
        findings.extend(rule.run(executor, days, resolved))
    return DetectionReport(lookback_days=days, generated_at=generated_at.isoformat(), findings=findings)
