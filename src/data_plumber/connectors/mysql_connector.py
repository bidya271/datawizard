"""MySQL connector: run read-only SQL and return a DataFrame."""

import os
from typing import Any

import pandas as pd
from sqlalchemy import create_engine, text

from .base import BaseConnector


class MySQLConnector(BaseConnector):
    """Connect to MySQL via SQLAlchemy and run queries."""

    def __init__(self, database_url: str | None = None):
        self._url = database_url or os.environ.get("MYSQL_URL")
        if not self._url:
            raise ValueError(
                "MySQL URL required. Set MYSQL_URL or pass database_url= to MySQLConnector."
            )
        self._engine = create_engine(self._url)

    @property
    def source_id(self) -> str:
        return "mysql"

    def run_query(self, query: str, params: dict[str, Any] | None = None) -> pd.DataFrame:
        with self._engine.connect() as conn:
            result = conn.execute(text(query), params or {})
            rows = result.fetchall()
            names = result.keys()
        return pd.DataFrame(rows, columns=names)

    def get_schema(self) -> list[dict[str, Any]]:
        """Return list of {table, columns: [{name, type}]} for current MySQL database."""
        q = """
        SELECT table_name, column_name, data_type
        FROM information_schema.columns
        WHERE table_schema = DATABASE()
        ORDER BY table_name, ordinal_position
        """
        df = self.run_query(q)
        if df.empty:
            return []

        # Some MySQL drivers/collations return uppercase metadata column names.
        # Normalize keys so introspection works consistently.
        df = df.rename(columns={c: str(c).lower() for c in df.columns})
        required = {"table_name", "column_name", "data_type"}
        missing = required.difference(df.columns)
        if missing:
            raise ValueError(
                f"Unexpected schema metadata shape. Missing columns: {sorted(missing)}; "
                f"available columns: {list(df.columns)}"
            )

        tables: dict[str, list[dict[str, str]]] = {}
        for _, row in df.iterrows():
            t = row["table_name"]
            if t not in tables:
                tables[t] = []
            tables[t].append({"name": row["column_name"], "type": row["data_type"]})
        return [{"table": t, "columns": cols} for t, cols in tables.items()]
