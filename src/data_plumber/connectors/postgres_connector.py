"""PostgreSQL connector: run read-only SQL and return a DataFrame."""

import os
from typing import Any

import pandas as pd
from sqlalchemy import create_engine, text

from .base import BaseConnector


class PostgresConnector(BaseConnector):
    """Connect to PostgreSQL via SQLAlchemy and run queries."""

    def __init__(self, database_url: str | None = None):
        self._url = database_url or os.environ.get("DATABASE_URL")
        if not self._url:
            raise ValueError(
                "PostgreSQL URL required. Set DATABASE_URL or pass database_url= to PostgresConnector."
            )
        self._engine = create_engine(self._url)

    @property
    def source_id(self) -> str:
        return "postgres"

    def run_query(self, query: str, params: dict[str, Any] | None = None) -> pd.DataFrame:
        with self._engine.connect() as conn:
            result = conn.execute(text(query), params or {})
            rows = result.fetchall()
            names = result.keys()
        return pd.DataFrame(rows, columns=names)

    def get_schema(self) -> list[dict[str, Any]]:
        """Return list of {schema, table, columns: [{name, type}]} for user tables."""
        q = """
        SELECT table_schema, table_name, column_name, data_type
        FROM information_schema.columns
        WHERE table_schema NOT IN ('pg_catalog', 'information_schema')
          AND table_schema NOT LIKE 'pg_toast%'
        ORDER BY table_schema, table_name, ordinal_position
        """
        df = self.run_query(q)
        tables: dict[tuple[str, str], list[dict[str, str]]] = {}
        for _, row in df.iterrows():
            schema_name = row["table_schema"]
            table_name = row["table_name"]
            key = (schema_name, table_name)
            if key not in tables:
                tables[key] = []
            tables[key].append({"name": row["column_name"], "type": row["data_type"]})
        return [{"schema": s, "table": t, "columns": cols} for (s, t), cols in tables.items()]
