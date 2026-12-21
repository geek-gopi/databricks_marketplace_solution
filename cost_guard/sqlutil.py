"""SQL helpers that stay valid inside Databricks and in local tests."""

from __future__ import annotations

import re
from typing import Any, Protocol

from cost_guard import statuses

_CHECK_ID = re.compile(r"^[a-z0-9_.:-]+$")
_SYSTEM_TABLE = re.compile(r"^system\.[a-z_]+\.[a-z0-9_]+$")
_COLUMN = re.compile(r"^[a-z_][a-z0-9_]*$")


class SqlExecutor(Protocol):
    """Anything that can run a SELECT and return rows as dictionaries.

    The Spark adapter in cost_guard.runtime satisfies this protocol, and
    so do the scripted executors in the tests. It is defined once, here,
    instead of once per module that needs it.
    """

    def query(self, statement: str) -> list[dict[str, Any]]:
        """Run a SELECT and return rows as dictionaries."""


def validated_lookback_days(days: int) -> int:
    """Return a lookback that is safe to interpolate into SQL."""
    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 366:
        raise ValueError("lookback_days must be an integer from 1 to 366")
    return days


def require_system_table(name: str) -> str:
    if not _SYSTEM_TABLE.fullmatch(name):
        raise ValueError(f"Refusing unexpected table name: {name}")
    return name


def require_column(name: str) -> str:
    if not _COLUMN.fullmatch(name):
        raise ValueError(f"Refusing unexpected column name: {name}")
    return name


def tagged(check_id: str, statement: str) -> str:
    if not _CHECK_ID.fullmatch(check_id):
        raise ValueError(f"Refusing unexpected check id: {check_id}")
    body = statement.strip()
    return f"-- cost_guard_check: {check_id}\n{body}\n"


def check_id_from(statement: str) -> str:
    first = statement.lstrip().splitlines()[0]
    prefix = "-- cost_guard_check:"
    if not first.startswith(prefix):
        raise ValueError("SQL statement is missing a cost_guard_check tag")
    return first[len(prefix) :].strip()


def short_error(exc: BaseException, limit: int = 400) -> str:
    text = " ".join(str(exc).split())
    if len(text) > limit:
        return text[: limit - 3] + "..."
    return text


def classify_sql_error(exc: BaseException) -> str:
    """Map a Spark/Databricks failure onto a coverage status.

    A numeric zero is never inferred from an exception. The return values
    are the named statuses in cost_guard.statuses.
    """
    message = f"{type(exc).__name__}: {exc}".upper()
    if any(
        token in message
        for token in (
            "TABLE_OR_VIEW_NOT_FOUND",
            "TABLE_NOT_FOUND",
            "SCHEMA_NOT_FOUND",
            "CATALOG_NOT_FOUND",
            "TABLE OR VIEW NOT FOUND",
        )
    ):
        return statuses.NOT_FOUND
    if any(
        token in message
        for token in (
            "INSUFFICIENT_PERMISSIONS",
            "PERMISSION_DENIED",
            "UNAUTHORIZED",
            "ACCESS_DENIED",
            "INSUFFICIENT PRIVILEGES",
        )
    ):
        return statuses.PERMISSION_DENIED
    if any(
        token in message
        for token in (
            "UNRESOLVED_COLUMN",
            "UNRESOLVED_FIELD",
            "FIELD_NOT_FOUND",
            "NO_SUCH_STRUCT_FIELD",
            "CANNOT BE RESOLVED",
            "NO SUCH STRUCT FIELD",
        )
    ):
        return statuses.FIELD_MISSING
    return statuses.ERROR

