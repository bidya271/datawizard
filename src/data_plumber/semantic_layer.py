"""
Load and expose the semantic layer: table and column definitions in natural language.
The agent uses this to map user questions to the right tables and columns.
"""

from pathlib import Path
import re
from typing import Any

import yaml


def _config_path() -> Path:
    base = Path(__file__).resolve().parent.parent.parent
    return base / "config" / "semantic_layer.yaml"


def _sanitize_yaml_for_parse(text: str) -> str:
    candidate = (text or "").strip()
    candidate = re.sub(r"^\s*```(?:yaml|yml)?\s*", "", candidate, flags=re.IGNORECASE)
    candidate = re.sub(r"\s*```\s*$", "", candidate)
    previous = None
    while previous != candidate:
        previous = candidate
        candidate = re.sub(r",\s*,", ", null,", candidate)
    candidate = re.sub(r",\s*([\]\}])", r"\1", candidate)
    return candidate


def _safe_load_yaml(text: str) -> dict[str, Any]:
    raw = (text or "").strip()
    if not raw:
        return {}
    attempts = [raw]
    sanitized = _sanitize_yaml_for_parse(raw)
    if sanitized != raw:
        attempts.append(sanitized)
    for candidate in attempts:
        try:
            loaded = yaml.safe_load(candidate) or {}
            if isinstance(loaded, dict):
                return loaded
            return {}
        except Exception:
            continue
    return {}


def load_semantic_layer() -> dict[str, Any]:
    """Load semantic_layer.yaml from config/."""
    path = _config_path()
    if not path.exists():
        return {"sources": [], "tables": []}
    with path.open() as f:
        return _safe_load_yaml(f.read())


def _normalize_column(column: Any) -> dict[str, Any]:
    """Accept dict or string column entries; always return a dict."""
    if isinstance(column, dict):
        return column
    if isinstance(column, str):
        return {"name": column, "description": ""}
    return {"name": str(column), "description": ""}


def _normalize_table(table: Any) -> dict[str, Any] | None:
    """Accept dict table entries; ignore malformed table values."""
    if not isinstance(table, dict):
        return None
    cols = table.get("columns", [])
    if not isinstance(cols, list):
        cols = []
    table["columns"] = [_normalize_column(c) for c in cols]
    return table


def get_semantic_context_for_agent(yaml_content: str | None = None) -> str:
    """
    Build a single text block describing sources, tables, and columns
    for the agent to use when planning queries.
    If yaml_content is provided, use it instead of loading from file.
    """
    if yaml_content:
        data = _safe_load_yaml(yaml_content)
    else:
        data = load_semantic_layer()
    if not isinstance(data, dict):
        data = {}
    sources = data.get("sources", [])
    tables = data.get("tables", [])
    if not isinstance(sources, list):
        sources = []
    if not isinstance(tables, list):
        tables = []

    lines = ["# Data sources and schema (with natural-language descriptions)\n"]

    for s in sources:
        if not isinstance(s, dict):
            continue
        lines.append(f"Source: {s.get('id')} ({s.get('type')}) — {s.get('description', '')}")

    lines.append("")
    for t in tables:
        t = _normalize_table(t)
        if not t:
            continue
        source = t.get("source", "?")
        name = t.get("name", "?")
        dataset = t.get("dataset", "")
        schema = t.get("schema", "")
        full_name = f"{dataset}.{name}" if dataset else (f"{schema}.{name}" if schema else name)
        lines.append(f"## Table [{source}] {full_name}")
        lines.append(f"   {t.get('description', '')}")
        for c in t.get("columns", []):
            enum_values = c.get("enum") or []
            enum_mapping = c.get("enum_mapping") or {}
            if not isinstance(enum_values, list):
                enum_values = []
            if not isinstance(enum_mapping, dict):
                enum_mapping = {}
            if enum_values:
                enum_text = ", ".join(str(v) for v in enum_values)
                mapping_text = ""
                if enum_mapping:
                    pairs = ", ".join(f"{k}={v}" for k, v in list(enum_mapping.items())[:20])
                    mapping_text = f"; mapping: {pairs}"
                lines.append(
                    f"   - {c.get('name')}: {c.get('description', '')} "
                    f"(allowed values: {enum_text}{mapping_text})"
                )
            else:
                lines.append(f"   - {c.get('name')}: {c.get('description', '')}")
        lines.append("")

    return "\n".join(lines)
