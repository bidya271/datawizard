"""Base interface for running queries and returning DataFrames."""

from abc import ABC, abstractmethod
from typing import Any

import pandas as pd


class BaseConnector(ABC):
    """Abstract connector: execute a query and return a DataFrame."""

    @property
    @abstractmethod
    def source_id(self) -> str:
        """Identifier for this source (e.g. 'postgres', 'bigquery')."""
        pass

    @abstractmethod
    def run_query(self, query: str, params: dict[str, Any] | None = None) -> pd.DataFrame:
        """Execute the query and return results as a pandas DataFrame."""
        pass


def run_query(
    source_id: str,
    query: str,
    connectors: dict[str, BaseConnector],
    params: dict[str, Any] | None = None,
) -> pd.DataFrame:
    """Run a query on the given source using the provided connectors."""
    conn = connectors.get(source_id)
    if not conn:
        raise ValueError(f"Unknown source: {source_id}. Available: {list(connectors.keys())}")
    return conn.run_query(query, params=params)
