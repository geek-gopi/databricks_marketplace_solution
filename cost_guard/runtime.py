"""Databricks Spark adapter. Importing this module does not import pyspark."""

from __future__ import annotations

from typing import Any


class SparkSqlExecutor:
    """Run Cost Guard SQL through a notebook Spark session."""

    def __init__(self, spark_session: Any) -> None:
        self._spark = spark_session

    def query(self, statement: str) -> list[dict[str, Any]]:
        frame = self._spark.sql(statement)
        return [row.asDict(recursive=True) for row in frame.collect()]

    def execute(self, statement: str) -> None:
        self._spark.sql(statement)
