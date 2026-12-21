"""Named coverage statuses.

Detection has named constants in cost_guard.detection.models; these are
coverage's counterparts. They are plain strings on purpose: the values
travel into set membership, f-strings, and Spark tables, where str-mixin
Enum members would change behaviour. A typo in a constant name is a
NameError instead of a silently different status string.
"""

from __future__ import annotations

# Probe and read statuses: TableFact.status, the ProbeFacts *_status
# fields, and every value classify_sql_error may return.
OK = "ok"
EMPTY = "empty"
ERROR = "error"
NOT_FOUND = "not_found"
PERMISSION_DENIED = "permission_denied"
FIELD_MISSING = "field_missing"
OUTSIDE_LOOKBACK = "outside_lookback"
NOT_EVALUATED = "not_evaluated"
SKIPPED = "skipped"
FAILED = "failed"
PARTIAL = "partial"

# Workload-report statuses (ReportRow.status).
ANALYZABLE = "analyzable"
NOT_OBSERVED = "not_observed"
NOT_ACCESSIBLE = "not_accessible"
INSUFFICIENT_DATA = "insufficient_data"
INFORMATIONAL = "informational"
OPTIONAL_NOT_PRESENT = "optional_not_present"

READ_STATUSES = frozenset(
    {OK, EMPTY, ERROR, NOT_FOUND, PERMISSION_DENIED, FIELD_MISSING, OUTSIDE_LOOKBACK}
)
REPORT_STATUSES = frozenset(
    {
        ANALYZABLE,
        NOT_OBSERVED,
        NOT_ACCESSIBLE,
        INSUFFICIENT_DATA,
        PARTIAL,
        INFORMATIONAL,
        OUTSIDE_LOOKBACK,
        OPTIONAL_NOT_PRESENT,
    }
)
