"""CSV connector: query in-memory DataFrame loaded from an uploaded CSV."""

import re
import sqlite3
import warnings
from typing import Any

import pandas as pd

from .base import BaseConnector


class CsvConnector(BaseConnector):
    """Wraps a pandas DataFrame loaded from CSV. Supports simple SQL via pandasql-style filtering."""

    def __init__(self, df: pd.DataFrame, name: str = "uploaded_csv"):
        self._df = df
        self._query_df = self._prepare_query_dataframe(df)
        self._name = name

    @property
    def source_id(self) -> str:
        return "csv"

    def run_query(self, query: str, params: dict[str, Any] | None = None) -> pd.DataFrame:
        normalized_query = self._normalize_column_references(query)
        try:
            import duckdb

            # Register DataFrame under expected table aliases for SQL execution.
            conn = duckdb.connect()
            try:
                for alias in {self._name, "uploaded_csv", "csv"}:
                    conn.register(alias, self._query_df)
                return conn.execute(normalized_query).df()
            finally:
                conn.close()
        except ImportError:
            # Continue with sqlite fallback for production resilience.
            pass
        except Exception:
            # If DuckDB is installed but query fails, still attempt sqlite fallback.
            pass

        # Fallback SQL engine for environments where duckdb is not installed.
        # This keeps production functional for common SELECT/GROUP BY/ORDER BY queries.
        try:
            conn = sqlite3.connect(":memory:")
            try:
                for alias in {self._name, "uploaded_csv", "csv"}:
                    self._query_df.to_sql(alias, conn, if_exists="replace", index=False)
                return pd.read_sql_query(normalized_query, conn)
            finally:
                conn.close()
        except Exception:
            pass

        # Fallback: if query is just "SELECT * FROM <table>" return full DF
        q = query.strip().rstrip(";").lower()
        if q in (f"select * from {self._name}", "select * from uploaded_csv", "select * from csv"):
            return self._df
        raise ValueError(
            "CSV query execution failed for this SQL. Please retry with a simpler query."
        )

    def get_schema(self) -> list[dict[str, Any]]:
        cols = []
        for col_name in self._df.columns:
            col_schema: dict[str, Any] = {"name": col_name, "type": str(self._df[col_name].dtype)}
            enum_values = self._infer_enum_values(col_name)
            if enum_values:
                col_schema["enum"] = enum_values
            cols.append(col_schema)
        return [{"table": self._name, "columns": cols}]

    def _infer_enum_values(self, col_name: str, max_distinct: int = 25) -> list[str]:
        """
        Infer enum-like values from CSV data for low-cardinality columns.
        Skips likely identifier columns with mostly unique values.
        """
        series = self._df[col_name]
        non_null = series.dropna()
        if non_null.empty:
            return []

        distinct_count = int(non_null.nunique(dropna=True))
        if distinct_count == 0 or distinct_count > max_distinct:
            return []

        # Avoid expanding high-cardinality identifier-like columns into enums.
        if distinct_count == len(non_null):
            return []
        if "id" in col_name.lower() and distinct_count > 10:
            return []

        values: list[str] = []
        for value in non_null.value_counts(dropna=True).index.tolist():
            text = str(value).strip()
            if not text:
                continue
            if text not in values:
                values.append(text)
            if len(values) >= max_distinct:
                break
        return values

    def _prepare_query_dataframe(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Build a query-ready DataFrame by coercing date-like text columns into datetimes.
        This helps DuckDB date functions work on common CSV date formats.
        """
        query_df = df.copy()
        for col_name in query_df.columns:
            series = query_df[col_name]
            if series.dtype.kind not in ("O", "U", "S"):
                continue
            if not self._is_probably_date_column(col_name):
                continue
            converted = self._try_parse_datetime(series)
            if converted is not None:
                query_df[col_name] = converted
        return query_df

    def _is_probably_date_column(self, col_name: str) -> bool:
        name = col_name.lower()
        tokens = ("date", "time", "timestamp", "_at", " at", "on")
        return any(t in name for t in tokens)

    def _try_parse_datetime(self, series: pd.Series, min_success_ratio: float = 0.7) -> pd.Series | None:
        non_null = series.dropna()
        if non_null.empty:
            return None

        # Prefer explicit/common formats to avoid parse warnings.
        common_formats = (
            "%d-%b-%Y %H:%M",
            "%d-%b-%Y %H:%M:%S",
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d %H:%M",
            "%Y-%m-%d",
            "%d-%m-%Y %H:%M:%S",
            "%d-%m-%Y %H:%M",
            "%d/%m/%Y %H:%M:%S",
            "%d/%m/%Y %H:%M",
            "%d/%m/%Y",
            "%m/%d/%Y %H:%M:%S",
            "%m/%d/%Y %H:%M",
            "%m/%d/%Y",
        )
        for fmt in common_formats:
            parsed = pd.to_datetime(series, errors="coerce", format=fmt)
            success_ratio = float(parsed.notna().sum()) / float(len(non_null))
            if success_ratio >= min_success_ratio:
                return parsed

        # pandas>=2 supports mixed format parsing and is usually warning-free.
        try:
            parsed_mixed = pd.to_datetime(series, errors="coerce", format="mixed")
            success_ratio_mixed = float(parsed_mixed.notna().sum()) / float(len(non_null))
            if success_ratio_mixed >= min_success_ratio:
                return parsed_mixed
        except Exception:
            pass

        # Retry with day-first preference for region-formatted dates.
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message="Could not infer format")
            parsed_dayfirst = pd.to_datetime(series, errors="coerce", dayfirst=True)
        success_ratio_dayfirst = float(parsed_dayfirst.notna().sum()) / float(len(non_null))
        if success_ratio_dayfirst >= min_success_ratio:
            return parsed_dayfirst

        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message="Could not infer format")
            parsed_fallback = pd.to_datetime(series, errors="coerce")
        success_ratio_fallback = float(parsed_fallback.notna().sum()) / float(len(non_null))
        if success_ratio_fallback >= min_success_ratio:
            return parsed_fallback

        return None

    def _normalize_column_references(self, query: str) -> str:
        """
        Rewrite snake_case column references to quoted CSV column names with spaces.
        Example: Invoice_Date -> "Invoice Date".
        Also quotes bare spaced identifiers emitted by LLM (e.g. Invoice Number).
        """
        rewritten = query
        for col_name in self._df.columns:
            if " " not in col_name:
                continue
            snake = re.sub(r"[^a-z0-9]+", "_", col_name.lower()).strip("_")
            if not snake:
                continue
            # Avoid touching already quoted identifiers.
            pattern = rf'(?<!["\w]){re.escape(snake)}(?!["\w])'
            rewritten = re.sub(pattern, f'"{col_name}"', rewritten, flags=re.IGNORECASE)

            # Quote bare spaced identifiers like: Invoice Number -> "Invoice Number"
            # and table-qualified variants like: t.Invoice Number -> t."Invoice Number".
            tokens = [re.escape(t) for t in col_name.split()]
            phrase_pattern = r"\b" + r"\s+".join(tokens) + r"\b"
            spaced_pattern = rf'(?P<prefix>\b[a-zA-Z_][\w]*\.)?(?<![\'"])' + phrase_pattern + r'(?![\'"])'

            def _replace_spaced(match: re.Match[str]) -> str:
                prefix = match.group("prefix") or ""
                return f'{prefix}"{col_name}"'

            rewritten = re.sub(spaced_pattern, _replace_spaced, rewritten, flags=re.IGNORECASE)
        return rewritten
