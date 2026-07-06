"""
Agentic flow: user question → plan (source + SQL) → execute → metrics + deep-dive analysis.
"""

import json
import os
import re
from difflib import SequenceMatcher
from typing import Any

import pandas as pd
import yaml

from .connectors import BaseConnector, run_query
from .semantic_layer import get_semantic_context_for_agent

_SQL_COL_REF_PATTERN = r"(?:[`\"\[][^`\"\]]+[`\"\]]|[A-Za-z_][A-Za-z0-9_]*)(?:\.(?:[`\"\[][^`\"\]]+[`\"\]]|[A-Za-z_][A-Za-z0-9_]*))?"


def _format_generation_instructions(generation_instructions: str | None) -> str:
    text = str(generation_instructions or "").strip()
    if not text:
        return ""
    return (
        "\n# Additional business rules (must be respected in SQL)\n"
        f"{text}\n"
    )


def get_semantic_context(semantic_yaml: str | None, generation_instructions: str | None = None) -> str:
    """Context for query agent: from file if semantic_yaml is None, else from string."""
    base = get_semantic_context_for_agent(yaml_content=semantic_yaml)
    return base + _format_generation_instructions(generation_instructions)


def _get_connectors() -> dict[str, BaseConnector]:
    """Build connectors from env (Postgres, MySQL, and/or BigQuery)."""
    connectors: dict[str, BaseConnector] = {}
    if os.environ.get("DATABASE_URL"):
        from .connectors.postgres_connector import PostgresConnector
        connectors["postgres"] = PostgresConnector()
    if os.environ.get("MYSQL_URL"):
        from .connectors.mysql_connector import MySQLConnector
        connectors["mysql"] = MySQLConnector()
    try:
        from .connectors.bigquery_connector import BigQueryConnector
        connectors["bigquery"] = BigQueryConnector()
    except Exception:
        pass
    return connectors


def _call_llm(system: str, user: str, model: str = "gpt-4o-mini") -> str:
    """Call OpenAI API. Set OPENAI_API_KEY in env."""
    from openai import OpenAI
    client = OpenAI()
    resp = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    )
    return (resp.choices[0].message.content or "").strip()


def _strip_quotes(identifier: str) -> str:
    text = str(identifier or "").strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ('"', "'", "`"):
        return text[1:-1]
    return text


def _split_sql_select_list(select_clause: str) -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    in_single = False
    in_double = False
    i = 0
    while i < len(select_clause):
        ch = select_clause[i]
        if ch == "'" and not in_double:
            in_single = not in_single
            buf.append(ch)
            i += 1
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            buf.append(ch)
            i += 1
            continue
        if not in_single and not in_double:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth = max(0, depth - 1)
            elif ch == "," and depth == 0:
                parts.append("".join(buf).strip())
                buf = []
                i += 1
                continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def _extract_enum_mappings_from_reference(
    enum_reference_payload: Any,
) -> tuple[dict[str, dict[str, str]], dict[str, dict[str, dict[str, str]]]]:
    def _table_key_variants(table_key: str) -> set[str]:
        raw = str(table_key or "").strip().lower()
        if not raw:
            return set()
        out = {raw}
        short = raw.split(".")[-1]
        out.add(short)
        for key in list(out):
            if key.endswith("ies") and len(key) > 3:
                out.add(key[:-3] + "y")
            if key.endswith("es") and len(key) > 2:
                out.add(key[:-2])
            if key.endswith("s") and len(key) > 1:
                out.add(key[:-1])
        return {k for k in out if k}

    if not isinstance(enum_reference_payload, dict):
        return {}, {}
    by_col_all: dict[str, list[dict[str, str]]] = {}
    by_table_col: dict[str, dict[str, dict[str, str]]] = {}
    for table_key, col_map in enum_reference_payload.items():
        tkey = str(table_key or "").strip().lower()
        if not tkey or not isinstance(col_map, dict):
            continue
        variants = _table_key_variants(tkey)
        for v in variants:
            by_table_col.setdefault(v, {})
        for col_key, payload in col_map.items():
            ckey = str(col_key or "").strip().lower()
            if not ckey or not isinstance(payload, dict):
                continue
            mapping_raw = payload.get("mapping") or {}
            values_raw = payload.get("values") or []
            if not isinstance(mapping_raw, dict):
                mapping_raw = {}
            mapping: dict[str, str] = {}
            for k, v in mapping_raw.items():
                ks = str(k).strip()
                vs = str(v).strip()
                if ks and vs:
                    mapping[ks] = vs
            # Fallback parse from values entries like "100: Pending" / "100=Pending".
            if not mapping and isinstance(values_raw, list):
                for item in values_raw:
                    text = str(item or "").strip()
                    if not text:
                        continue
                    mm = re.match(r"^\s*([A-Za-z0-9_\-]{1,24})\s*(?:=|:|->)\s*(.+?)\s*$", text)
                    if not mm:
                        continue
                    ks = str(mm.group(1) or "").strip()
                    vs = str(mm.group(2) or "").strip()
                    if ks and vs:
                        mapping[ks] = vs
            if not mapping:
                continue
            for v in variants:
                by_table_col[v][ckey] = mapping
            by_col_all.setdefault(ckey, []).append(mapping)
            # Normalized alias key fallback: status_code/status_enum/status_id -> status
            nkey = re.sub(r"[^a-z0-9_]+", "_", ckey).strip("_")
            for suffix in ("_enum", "_code", "_id"):
                if nkey.endswith(suffix):
                    nkey = nkey[: -len(suffix)].strip("_")
            if nkey and nkey != ckey:
                for v in variants:
                    by_table_col[v][nkey] = mapping
                by_col_all.setdefault(nkey, []).append(mapping)
    by_col: dict[str, dict[str, str]] = {}
    for ckey, entries in by_col_all.items():
        if len(entries) == 1:
            by_col[ckey] = entries[0]
    return by_col, by_table_col


def _extract_enum_mappings(
    semantic_yaml: str | None,
    enum_reference_payload: Any = None,
) -> tuple[dict[str, dict[str, str]], dict[str, dict[str, dict[str, str]]]]:
    """
    Returns:
      - by_column: column_name -> mapping (only when unique across tables)
      - by_table_column: table_name -> column_name -> mapping
    """
    ref_by_col, ref_by_table_col = _extract_enum_mappings_from_reference(enum_reference_payload)
    if not semantic_yaml:
        return ref_by_col, ref_by_table_col
    try:
        parsed = yaml.safe_load(semantic_yaml) or {}
    except Exception:
        return ref_by_col, ref_by_table_col
    if not isinstance(parsed, dict):
        return ref_by_col, ref_by_table_col
    tables = parsed.get("tables") or []
    if not isinstance(tables, list):
        return ref_by_col, ref_by_table_col

    all_by_col: dict[str, list[dict[str, str]]] = {}
    by_table_column: dict[str, dict[str, dict[str, str]]] = {}
    for t in tables:
        if not isinstance(t, dict):
            continue
        tname = str(t.get("name") or "").strip().lower()
        cols = t.get("columns") or []
        if not tname or not isinstance(cols, list):
            continue
        by_table_column.setdefault(tname, {})
        for c in cols:
            if not isinstance(c, dict):
                continue
            cname = str(c.get("name") or "").strip().lower()
            mapping_raw = c.get("enum_mapping")
            if not cname or not isinstance(mapping_raw, dict):
                continue
            mapping: dict[str, str] = {}
            for k, v in mapping_raw.items():
                ks = str(k)
                vs = str(v)
                if ks and vs:
                    mapping[ks] = vs
            if not mapping:
                continue
            by_table_column[tname][cname] = mapping
            all_by_col.setdefault(cname, []).append(mapping)

    by_column: dict[str, dict[str, str]] = dict(ref_by_col)
    for cname, entries in all_by_col.items():
        if len(entries) == 1:
            by_column.setdefault(cname, entries[0])
    merged_table_col: dict[str, dict[str, dict[str, str]]] = {}
    for tname, cmap in ref_by_table_col.items():
        merged_table_col[tname] = dict(cmap)
    for tname, cmap in by_table_column.items():
        merged_table_col.setdefault(tname, {})
        for cname, mapping in cmap.items():
            merged_table_col[tname].setdefault(cname, mapping)
    return by_column, merged_table_col


def _lookup_enum_label(mapping: dict[str, str], raw_value: Any) -> str:
    if raw_value is None or (isinstance(raw_value, float) and pd.isna(raw_value)):
        return ""
    s = str(raw_value)
    if s in mapping:
        return mapping[s]
    # Numeric normalization: 100.0 -> 100
    try:
        f = float(raw_value)
        if f.is_integer():
            k = str(int(f))
            if k in mapping:
                return mapping[k]
    except Exception:
        pass
    return mapping.get(s.strip(), s)


def _normalize_enum_token(text: str) -> str:
    value = str(text or "").strip().lower()
    value = re.sub(r"[\s_\-]+", "", value)
    value = re.sub(r"[^a-z0-9]", "", value)
    return value


def _reverse_enum_mapping(mapping: dict[str, str]) -> dict[str, str]:
    reverse: dict[str, str] = {}
    for code, label in (mapping or {}).items():
        code_str = str(code).strip()
        label_str = str(label).strip()
        if not code_str or not label_str:
            continue
        for key in {label_str, _normalize_enum_token(label_str)}:
            if key and key not in reverse:
                reverse[key] = code_str
    return reverse


def _mapping_for_column_ref(
    col_ref: str,
    by_column: dict[str, dict[str, str]],
    by_table_column: dict[str, dict[str, dict[str, str]]],
    primary_table: str | None,
    table_aliases: dict[str, str] | None = None,
) -> dict[str, str] | None:
    parts = [p.strip() for p in (col_ref or "").split(".") if p.strip()]
    if not parts:
        return None
    col_name = _strip_quotes(parts[-1]).lower()
    table_name = _strip_quotes(parts[0]).lower() if len(parts) >= 2 else (primary_table or "")
    aliases = table_aliases or {}
    if table_name and table_name in aliases:
        table_name = aliases.get(table_name) or table_name
    if table_name:
        mapping = (by_table_column.get(table_name) or {}).get(col_name)
        if mapping:
            return mapping
        # Fallback for aliased refs when explicit alias mapping is unavailable.
        if primary_table and table_name != primary_table:
            mapping = (by_table_column.get(primary_table) or {}).get(col_name)
            if mapping:
                return mapping
    return by_column.get(col_name)


def _column_name_from_ref(col_ref: str) -> str:
    parts = [p.strip() for p in (col_ref or "").split(".") if p.strip()]
    if not parts:
        return ""
    return _strip_quotes(parts[-1]).lower()


def _extract_table_aliases(query: str | None) -> dict[str, str]:
    text = str(query or "")
    if not text:
        return {}
    aliases: dict[str, str] = {}
    for m in re.finditer(
        r"\b(?:from|join)\s+([`\"\[]?[\w\.]+[`\"\]]?)\s+(?:as\s+)?([`\"\[]?[\w]+[`\"\]]?)\b",
        text,
        flags=re.IGNORECASE,
    ):
        table_ref = _strip_quotes(str(m.group(1) or "")).strip().lower()
        alias = _strip_quotes(str(m.group(2) or "")).strip().lower()
        if not table_ref or not alias:
            continue
        short = table_ref.split(".")[-1]
        aliases[alias] = short
    return aliases


def _resolve_enum_code_for_value(
    col_ref: str,
    raw_value: str,
    by_column: dict[str, dict[str, str]],
    by_table_column: dict[str, dict[str, dict[str, str]]],
    primary_table: str | None,
    table_aliases: dict[str, str] | None = None,
) -> str | None:
    def _match_code_from_mapping(value_text: str, mapping_dict: dict[str, str]) -> str | None:
        probes = [value_text, _normalize_enum_token(value_text)]
        reverse = _reverse_enum_mapping(mapping_dict)
        for probe in probes:
            if probe in reverse:
                return reverse[probe]
        # Fuzzy label fallback for slight wording differences.
        target = _normalize_enum_token(value_text)
        if not target:
            return None
        best_code: str | None = None
        best_score = 0.0
        second_best = 0.0
        for code, label in (mapping_dict or {}).items():
            cand = _normalize_enum_token(label)
            if not cand:
                continue
            score = SequenceMatcher(None, target, cand).ratio()
            if score > best_score:
                second_best = best_score
                best_score = score
                best_code = str(code)
            elif score > second_best:
                second_best = score
        if best_code and best_score >= 0.72 and (best_score - second_best) >= 0.04:
            return best_code
        return None

    mapping = _mapping_for_column_ref(
        col_ref,
        by_column,
        by_table_column,
        primary_table,
        table_aliases=table_aliases,
    )
    if mapping:
        mapped = _match_code_from_mapping(raw_value, mapping)
        if mapped:
            return mapped

    # Fallback: if table-specific lookup misses, scan all mappings for this column.
    col_name = _column_name_from_ref(col_ref)
    if not col_name:
        return None
    candidate_codes: set[str] = set()
    if col_name in by_column:
        mapped = _match_code_from_mapping(raw_value, by_column[col_name])
        if mapped:
            candidate_codes.add(mapped)
    for cmap in by_table_column.values():
        if not isinstance(cmap, dict):
            continue
        mapping_any = cmap.get(col_name)
        if not isinstance(mapping_any, dict):
            continue
        mapped = _match_code_from_mapping(raw_value, mapping_any)
        if mapped:
            candidate_codes.add(mapped)
    if len(candidate_codes) == 1:
        return next(iter(candidate_codes))
    return None


def _rewrite_enum_filters_to_codes(
    query: str | None,
    semantic_yaml: str | None,
    enum_reference_payload: Any = None,
) -> str | None:
    if not query:
        return query
    by_column, by_table_column = _extract_enum_mappings(semantic_yaml, enum_reference_payload=enum_reference_payload)
    if not by_column and not by_table_column:
        return query
    primary_table = _extract_primary_table_from_query(query)
    table_aliases = _extract_table_aliases(query)
    rewritten = query

    def _replace_eq(match: re.Match[str]) -> str:
        col_ref = match.group("col") or ""
        raw_value = match.group("value") or ""
        mapped = _resolve_enum_code_for_value(
            col_ref,
            raw_value,
            by_column,
            by_table_column,
            primary_table,
            table_aliases=table_aliases,
        )
        if not mapped:
            return match.group(0)
        escaped = mapped.replace("'", "''")
        return f"{col_ref} = '{escaped}'"

    rewritten = re.sub(
        rf"(?P<col>{_SQL_COL_REF_PATTERN})\s*=\s*'(?P<value>[^']*)'",
        _replace_eq,
        rewritten,
        flags=re.IGNORECASE,
    )

    def _replace_in(match: re.Match[str]) -> str:
        col_ref = match.group("col") or ""
        values_str = match.group("values") or ""
        mapping = _mapping_for_column_ref(col_ref, by_column, by_table_column, primary_table)
        if not mapping:
            return match.group(0)
        reverse = _reverse_enum_mapping(mapping)
        if not reverse:
            return match.group(0)
        values = re.findall(r"'([^']*)'", values_str)
        if not values:
            return match.group(0)
        rewritten_values: list[str] = []
        changed = False
        for value in values:
            mapped = _resolve_enum_code_for_value(
                col_ref,
                value,
                by_column,
                by_table_column,
                primary_table,
                table_aliases=table_aliases,
            )
            if mapped:
                rewritten_values.append("'" + mapped.replace("'", "''") + "'")
                changed = True
            else:
                rewritten_values.append("'" + value.replace("'", "''") + "'")
        if not changed:
            return match.group(0)
        return f"{col_ref} IN ({', '.join(rewritten_values)})"

    rewritten = re.sub(
        rf"(?P<col>{_SQL_COL_REF_PATTERN})\s+IN\s*\((?P<values>(?:\s*'[^']*'\s*,?)+)\)",
        _replace_in,
        rewritten,
        flags=re.IGNORECASE,
    )
    return rewritten


def _format_sql_literal_for_replacement(code: str, original_literal: str) -> str:
    token = str(code or "").strip()
    if not token:
        return original_literal
    if original_literal.strip().startswith("'"):
        return "'" + token.replace("'", "''") + "'"
    if re.fullmatch(r"-?\d+(?:\.\d+)?", token):
        return token
    return "'" + token.replace("'", "''") + "'"


def _rewrite_enum_case_branches_to_codes(
    query: str | None,
    semantic_yaml: str | None,
    enum_reference_payload: Any = None,
) -> str | None:
    if not query:
        return query
    by_column, by_table_column = _extract_enum_mappings(semantic_yaml, enum_reference_payload=enum_reference_payload)
    if not by_column and not by_table_column:
        return query
    primary_table = _extract_primary_table_from_query(query)
    table_aliases = _extract_table_aliases(query)

    def _replace_when_eq(match: re.Match[str]) -> str:
        col_ref = match.group("col") or ""
        value_literal = match.group("value") or ""
        label = match.group("label") or ""
        code = _resolve_enum_code_for_value(
            col_ref,
            label,
            by_column,
            by_table_column,
            primary_table,
            table_aliases=table_aliases,
        )
        if not code:
            return match.group(0)
        replacement = _format_sql_literal_for_replacement(code, value_literal)
        if replacement == value_literal:
            return match.group(0)
        return f"{match.group('prefix')}{col_ref} = {replacement}{match.group('suffix')}"

    return re.sub(
        rf"(?P<prefix>\bWHEN\s+)(?P<col>{_SQL_COL_REF_PATTERN})\s*=\s*(?P<value>'[^']*'|-?\d+(?:\.\d+)?)\s*(?P<suffix>THEN\s*'(?P<label>[^']*)')",
        _replace_when_eq,
        query,
        flags=re.IGNORECASE,
    )


def _sql_literal(value: str) -> str:
    token = str(value or "").strip()
    if re.fullmatch(r"-?\d+(?:\.\d+)?", token):
        return token
    return "'" + token.replace("'", "''") + "'"


def _rewrite_enum_case_select_exprs(
    query: str | None,
    semantic_yaml: str | None,
    source: str | None,
    enum_reference_payload: Any = None,
) -> str | None:
    """
    Aggressive deterministic rewrite:
    If a SELECT expression is CASE on an enum column, rebuild branches from known mapping.
    This prevents invented code literals (e.g., 1/2/3/4) from leaking to execution.
    """
    if not query:
        return query
    by_column, by_table_column = _extract_enum_mappings(semantic_yaml, enum_reference_payload=enum_reference_payload)
    if not by_column and not by_table_column:
        return query
    m = re.search(r"^\s*select\s+(.*?)\s+from\s", query, flags=re.IGNORECASE | re.DOTALL)
    if not m:
        return query
    select_clause = m.group(1)
    exprs = _split_sql_select_list(select_clause)
    if not exprs:
        return query

    primary_table = _extract_primary_table_from_query(query)
    table_aliases = _extract_table_aliases(query)
    rewritten_exprs: list[str] = []
    changed = False
    for expr in exprs:
        stripped = expr.strip()
        case_match = re.match(
            r"^\s*CASE\s+(?P<body>.+?)\s+END\s+AS\s+(?P<alias>[`\"\[]?[\w\s]+[`\"\]]?)\s*$",
            stripped,
            flags=re.IGNORECASE | re.DOTALL,
        )
        if not case_match:
            rewritten_exprs.append(expr)
            continue
        body = case_match.group("body") or ""
        alias = case_match.group("alias") or "label"
        col_match = re.search(rf"\bWHEN\s+(?P<col>{_SQL_COL_REF_PATTERN})\s*=", body, flags=re.IGNORECASE)
        if not col_match:
            rewritten_exprs.append(expr)
            continue
        col_ref = str(col_match.group("col") or "").strip()
        mapping = _mapping_for_column_ref(
            col_ref,
            by_column,
            by_table_column,
            primary_table,
            table_aliases=table_aliases,
        )
        if not mapping:
            rewritten_exprs.append(expr)
            continue
        when_parts: list[str] = []
        for code, label in list(mapping.items())[:300]:
            code_lit = _sql_literal(str(code))
            label_lit = "'" + str(label).replace("'", "''") + "'"
            when_parts.append(f"WHEN {col_ref} = {code_lit} THEN {label_lit}")
        if not when_parts:
            rewritten_exprs.append(expr)
            continue
        rebuilt = (
            f"CASE {' '.join(when_parts)} "
            f"ELSE {_cast_expr(col_ref, source or '')} END AS {alias}"
        )
        rewritten_exprs.append(rebuilt)
        changed = True

    if not changed:
        return query
    new_select = ", ".join(rewritten_exprs)
    return query[:m.start(1)] + new_select + query[m.end(1):]


def _rewrite_distinct_enum_case_to_raw_alias(query: str | None) -> str | None:
    """
    Safety fallback for a common bad pattern:
    SELECT DISTINCT CASE WHEN <enum_col>=... THEN 'Label' ... END AS <alias> FROM ...
    -> SELECT DISTINCT <enum_col> AS <alias> FROM ...
    This delegates final label rendering to API enum resolution instead of trusting invented CASE literals.
    """
    if not query:
        return query
    m = re.match(
        r"^\s*SELECT\s+DISTINCT\s+CASE\s+(?P<body>.*?)\s+END\s+AS\s+(?P<alias>[`\"\[]?[\w\s]+[`\"\]]?)\s+FROM\s+(?P<tail>.+?)\s*;?\s*$",
        str(query),
        flags=re.IGNORECASE | re.DOTALL,
    )
    if not m:
        return query
    body = str(m.group("body") or "")
    alias = str(m.group("alias") or "").strip()
    tail = str(m.group("tail") or "").strip()
    col_match = re.search(rf"\bWHEN\s+(?P<col>{_SQL_COL_REF_PATTERN})\s*=", body, flags=re.IGNORECASE)
    if not col_match:
        return query
    col_ref = str(col_match.group("col") or "").strip()
    if not col_ref or not alias or not tail:
        return query
    return f"SELECT DISTINCT {col_ref} AS {alias} FROM {tail};"


def _augment_df_with_enum_labels(
    df: pd.DataFrame,
    semantic_yaml: str | None,
    enum_reference_payload: Any = None,
    query: str | None = None,
) -> tuple[pd.DataFrame, bool]:
    """
    Ensure result data has *_name columns for enum-coded values when semantic mapping exists.
    This is deterministic and runs before chart rendering payload is returned.
    """
    if not isinstance(df, pd.DataFrame) or df.empty:
        return df, False
    by_column, by_table_column = _extract_enum_mappings(semantic_yaml, enum_reference_payload=enum_reference_payload)
    if not by_column and not by_table_column:
        return df, False
    out = df.copy()
    changed = 0
    table_name = _extract_primary_table_from_query(query or "")
    table_map = (by_table_column.get(table_name) or {}) if table_name else {}

    # Resolve enum-coded values in-place so responses always show labels.
    for col in list(out.columns):
        base = str(col).strip()
        key = base.lower()
        if key.endswith("_name"):
            continue
        mapping = table_map.get(key) or by_column.get(key)
        if not mapping:
            continue
        out[col] = out[col].map(lambda v: _lookup_enum_label(mapping, v))
        changed += 1

    # If query returned both raw and *_name columns, prefer resolved label output.
    for col in list(out.columns):
        name_col = str(col)
        if not name_col.lower().endswith("_name"):
            continue
        base_col = name_col[:-5]
        if base_col in out.columns:
            out[base_col] = out[name_col]
            out = out.drop(columns=[name_col])
            changed += 1

    return out, changed > 0


def _cast_expr(expr: str, source: str) -> str:
    s = (source or "").lower()
    if s == "bigquery":
        return f"CAST({expr} AS STRING)"
    if s == "mysql":
        return f"CAST({expr} AS CHAR)"
    return f"CAST({expr} AS VARCHAR)"


def _quote_alias(alias: str) -> str:
    return f"\"{alias}\""


def _inject_enum_case_columns(
    query: str | None,
    semantic_yaml: str | None,
    source: str | None,
    enum_reference_payload: Any = None,
) -> str | None:
    if not query:
        return query
    by_column, by_table_column = _extract_enum_mappings(semantic_yaml, enum_reference_payload=enum_reference_payload)
    if not by_column and not by_table_column:
        return query
    primary_table = _extract_primary_table_from_query(query)
    table_aliases = _extract_table_aliases(query)

    m = re.search(r"^\s*select\s+(.*?)\s+from\s", query, flags=re.IGNORECASE | re.DOTALL)
    if not m:
        return query
    select_clause = m.group(1)
    exprs = _split_sql_select_list(select_clause)
    if not exprs:
        return query

    injected: list[str] = []
    for expr in exprs:
        stripped = expr.strip()
        # Match simple column projection: col, table.col, "col", table."col", optionally with alias
        col_match = re.match(
            r"^(?P<col>(?:[`\"\[]?[\w\s]+[`\"\]]?\.)?[`\"\[]?[\w\s]+[`\"\]]?)"
            r"(?:\s+as\s+(?P<alias>[`\"\[]?[\w\s]+[`\"\]]?))?$",
            stripped,
            flags=re.IGNORECASE,
        )
        if not col_match:
            continue
        col_ref = col_match.group("col") or ""
        alias_raw = col_match.group("alias") or ""
        ref_parts = [p.strip() for p in col_ref.split(".") if p.strip()]
        col_name = _strip_quotes(ref_parts[-1]).lower() if ref_parts else ""
        table_name = _strip_quotes(ref_parts[0]).lower() if len(ref_parts) >= 2 else ""
        if not col_name:
            continue
        mapping = None
        mapping = _mapping_for_column_ref(
            col_ref,
            by_column,
            by_table_column,
            primary_table,
            table_aliases=table_aliases,
        )
        if not mapping:
            continue
        alias = _strip_quotes(alias_raw).strip() if alias_raw else col_name
        alias = alias.lower().replace(" ", "_")
        out_alias = f"{alias}_name"

        casted = _cast_expr(col_ref, source or "")
        when_parts = []
        for k, v in list(mapping.items())[:200]:
            key = str(k).replace("'", "''")
            val = str(v).replace("'", "''")
            when_parts.append(f"WHEN '{key}' THEN '{val}'")
        if not when_parts:
            continue
        case_expr = f"CASE {casted} {' '.join(when_parts)} ELSE {casted} END AS {_quote_alias(out_alias)}"
        injected.append(case_expr)

    if not injected:
        return query
    new_select = f"{select_clause}, " + ", ".join(injected)
    return query[:m.start(1)] + new_select + query[m.end(1):]


def _extract_unknown_column_from_error(error: Exception) -> str | None:
    msg = str(error or "")
    # MySQL style: Unknown column 'created_at' in 'field list'
    m = re.search(r"Unknown column ['`\"]([^'`\"]+)['`\"]", msg, flags=re.IGNORECASE)
    if m:
        return m.group(1).strip()
    # DuckDB/Postgres style: Referenced column "x" not found
    m = re.search(r"Referenced column ['`\"]([^'`\"]+)['`\"] not found", msg, flags=re.IGNORECASE)
    if m:
        return m.group(1).strip()
    return None


def _extract_primary_table_from_query(query: str) -> str | None:
    if not query:
        return None
    m = re.search(r"\bfrom\s+([`\"\[]?[\w\.]+[`\"\]]?)", query, flags=re.IGNORECASE)
    if not m:
        return None
    table_ref = m.group(1).strip()
    table_ref = _strip_quotes(table_ref)
    if "." in table_ref:
        table_ref = table_ref.split(".")[-1]
    return table_ref.strip().lower() or None


def _semantic_table_columns(semantic_yaml: str | None, table_name: str | None) -> list[dict[str, Any]]:
    if not semantic_yaml or not table_name:
        return []
    try:
        parsed = yaml.safe_load(semantic_yaml) or {}
    except Exception:
        return []
    if not isinstance(parsed, dict):
        return []
    table_name = table_name.lower()
    for t in parsed.get("tables") or []:
        if not isinstance(t, dict):
            continue
        name = str(t.get("name") or "").strip().lower()
        if name != table_name:
            continue
        cols = t.get("columns") or []
        if isinstance(cols, list):
            return [c for c in cols if isinstance(c, dict)]
    return []


def _connector_table_columns(connector: BaseConnector, table_name: str | None) -> list[dict[str, Any]]:
    if not connector or not table_name or not hasattr(connector, "get_schema"):
        return []
    try:
        schema = connector.get_schema()
    except Exception:
        return []
    if not isinstance(schema, list):
        return []
    target = table_name.lower()
    for t in schema:
        if not isinstance(t, dict):
            continue
        name = str(t.get("table") or t.get("name") or "").strip().lower()
        if name != target:
            continue
        cols = t.get("columns") or []
        out: list[dict[str, Any]] = []
        if isinstance(cols, list):
            for c in cols:
                if isinstance(c, dict):
                    out.append({
                        "name": str(c.get("name") or "").strip(),
                        "type": str(c.get("type") or "").strip(),
                        "description": str(c.get("description") or "").strip(),
                    })
                elif isinstance(c, str):
                    out.append({"name": c.strip(), "type": "", "description": ""})
        return [c for c in out if c.get("name")]
    return []


def _looks_like_temporal(name: str, col_type: str, description: str) -> bool:
    text = f"{name} {col_type} {description}".lower()
    keywords = ("date", "time", "timestamp", "created", "updated", "month", "day")
    return any(k in text for k in keywords)


_COLUMN_SYNONYMS: dict[str, set[str]] = {
    "state": {"status", "status_code", "state_code"},
    "status": {"state", "state_code", "status_code"},
    "created": {"created_at", "created_on", "creation_date"},
    "updated": {"updated_at", "updated_on", "modified_at"},
}


def _normalize_col_name(name: str) -> str:
    return re.sub(r"[^a-z0-9_]+", "_", str(name or "").strip().lower()).strip("_")


def _pick_replacement_column(unknown_col: str, semantic_cols: list[dict[str, Any]]) -> str | None:
    unknown = (unknown_col or "").lower()
    if not semantic_cols:
        return None
    # Prefer time-like replacement for time-like missing columns.
    if any(k in unknown for k in ("date", "time", "created", "updated")):
        for c in semantic_cols:
            name = str(c.get("name") or "").strip()
            col_type = str(c.get("type") or "").strip()
            desc = str(c.get("description") or "").strip()
            if name and _looks_like_temporal(name, col_type, desc):
                return name
    # For *_id columns, pick a table id-like column if present.
    if unknown.endswith("_id") or unknown == "id":
        for c in semantic_cols:
            name = str(c.get("name") or "").strip()
            if not name:
                continue
            lname = name.lower()
            if lname == "id" or lname.endswith("_id"):
                return name
    normalized_unknown = _normalize_col_name(unknown)
    synonyms = _COLUMN_SYNONYMS.get(normalized_unknown, set())
    # Prefer exact/synonym match for semantic aliases like state -> status.
    for c in semantic_cols:
        name = str(c.get("name") or "").strip()
        if not name:
            continue
        lname = _normalize_col_name(name)
        if lname == normalized_unknown or lname in synonyms:
            return name
    # Fuzzy fallback for close column names.
    best_name: str | None = None
    best_score = 0.0
    for c in semantic_cols:
        name = str(c.get("name") or "").strip()
        if not name:
            continue
        lname = _normalize_col_name(name)
        score = SequenceMatcher(None, normalized_unknown, lname).ratio()
        if score > best_score:
            best_score = score
            best_name = name
    if best_name and best_score >= 0.62:
        return best_name
    return None


def _tokenize_col_name(name: str) -> set[str]:
    parts = re.split(r"[^a-z0-9]+", _normalize_col_name(name))
    return {p for p in parts if p}


def _is_probably_numeric_col(name: str, col_type: str, description: str) -> bool:
    text = f"{name} {col_type} {description}".lower()
    if any(k in text for k in ("int", "float", "double", "decimal", "numeric", "number")):
        return True
    numeric_keywords = ("amount", "amt", "total", "sum", "price", "cost", "revenue", "sales", "count", "qty", "quantity")
    return any(k in text for k in numeric_keywords)


def _rank_replacement_candidates(
    unknown_col: str,
    failed_query: str,
    semantic_cols: list[dict[str, Any]],
) -> list[str]:
    unknown = _normalize_col_name(unknown_col)
    if not unknown or not semantic_cols:
        return []
    synonyms = _COLUMN_SYNONYMS.get(unknown, set())
    unknown_tokens = _tokenize_col_name(unknown)
    wants_temporal = any(k in unknown for k in ("date", "time", "created", "updated"))
    wants_id = unknown.endswith("_id") or unknown == "id"
    aggregate_on_unknown = bool(
        re.search(
            rf"\b(sum|avg|min|max)\s*\(\s*(?:[`\"\[])?{re.escape(str(unknown_col))}(?:[`\"\]])?\s*\)",
            failed_query or "",
            flags=re.IGNORECASE,
        )
    )

    scored: list[tuple[float, str]] = []
    for c in semantic_cols:
        name = str(c.get("name") or "").strip()
        if not name:
            continue
        lname = _normalize_col_name(name)
        ctype = str(c.get("type") or "").strip()
        cdesc = str(c.get("description") or "").strip()
        score = 0.0
        if lname == unknown:
            score += 100.0
        if lname in synonyms:
            score += 80.0
        score += 40.0 * SequenceMatcher(None, unknown, lname).ratio()
        ctokens = _tokenize_col_name(lname)
        if unknown_tokens and ctokens:
            overlap = len(unknown_tokens & ctokens) / max(1, len(unknown_tokens | ctokens))
            score += 30.0 * overlap
        if wants_temporal and _looks_like_temporal(name, ctype, cdesc):
            score += 20.0
        if wants_id and (lname == "id" or lname.endswith("_id")):
            score += 18.0
        if aggregate_on_unknown and _is_probably_numeric_col(name, ctype, cdesc):
            score += 22.0
        # Slightly prefer columns sharing common business amount tokens.
        if any(k in unknown for k in ("amount", "amt", "sales", "revenue")) and any(k in lname for k in ("amount", "amt", "sales", "revenue", "total", "paid")):
            score += 10.0
        scored.append((score, name))

    scored.sort(key=lambda x: x[0], reverse=True)
    ordered: list[str] = []
    for score, name in scored:
        if name not in ordered and score > 15.0:
            ordered.append(name)
        if len(ordered) >= 10:
            break
    if not ordered:
        fallback = _pick_replacement_column(unknown_col, semantic_cols)
        if fallback:
            ordered.append(fallback)
    return ordered


def _replace_identifier(query: str, old: str, new: str) -> str:
    if not query or not old or not new or old == new:
        return query
    # Replace quoted and unquoted occurrences conservatively.
    patterns = [
        (rf'(["`]){re.escape(old)}\1', lambda m: f'{m.group(1)}{new}{m.group(1)}'),
        (rf"\b{re.escape(old)}\b", new),
    ]
    out = query
    for pattern, repl in patterns:
        out = re.sub(pattern, repl, out, flags=re.IGNORECASE)
    return out


def _attempt_schema_mismatch_repair(
    failed_query: str,
    error: Exception,
    connectors: dict[str, BaseConnector],
    source: str,
    semantic_yaml: str | None,
) -> tuple[pd.DataFrame, str] | None:
    unknown_col = _extract_unknown_column_from_error(error)
    table_name = _extract_primary_table_from_query(failed_query)
    if not unknown_col or not table_name:
        return None
    connector = connectors.get(source)
    live_cols = _connector_table_columns(connector, table_name) if connector else []
    semantic_cols = _semantic_table_columns(semantic_yaml, table_name)
    candidates = live_cols or semantic_cols
    replacement_candidates = _rank_replacement_candidates(unknown_col, failed_query, candidates)
    if not replacement_candidates and live_cols and semantic_cols:
        replacement_candidates = _rank_replacement_candidates(unknown_col, failed_query, semantic_cols)
    if not replacement_candidates:
        return None

    for replacement in replacement_candidates:
        repaired_query = _replace_identifier(failed_query, unknown_col, replacement)
        if repaired_query.strip() == failed_query.strip():
            continue
        try:
            df = run_query(source, repaired_query, connectors)
            return df, repaired_query
        except Exception:
            continue
    return None


def _extract_simple_where_filter_columns(query: str) -> list[str]:
    if not query:
        return []
    cols: list[str] = []
    for m in re.finditer(
        rf"(?P<col>{_SQL_COL_REF_PATTERN})\s*(?:=|IN)\s*(?:'[^']*'|\((?:\s*'[^']*'\s*,?)+\))",
        query,
        flags=re.IGNORECASE,
    ):
        col_ref = str(m.group("col") or "").strip()
        col_name = _column_name_from_ref(col_ref)
        if col_name and col_name not in cols:
            cols.append(col_name)
        if len(cols) >= 6:
            break
    return cols


def _fetch_distinct_filter_values(
    source: str,
    connectors: dict[str, BaseConnector],
    table_name: str,
    columns: list[str],
    max_values: int = 12,
) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    if not table_name or not columns:
        return out
    safe_table = re.sub(r"[^a-zA-Z0-9_\.]", "", table_name)
    for col in columns:
        safe_col = re.sub(r"[^a-zA-Z0-9_]", "", col)
        if not safe_col:
            continue
        probe_sql = (
            f"SELECT DISTINCT {safe_col} AS value "
            f"FROM {safe_table} "
            f"WHERE {safe_col} IS NOT NULL "
            f"LIMIT {max_values};"
        )
        try:
            probe_df = run_query(source, probe_sql, connectors)
        except Exception:
            continue
        if probe_df.empty or "value" not in probe_df.columns:
            continue
        values: list[str] = []
        for value in probe_df["value"].tolist():
            text = str(value).strip()
            if not text or text in values:
                continue
            values.append(text)
            if len(values) >= max_values:
                break
        if values:
            out[safe_col.lower()] = values
    return out


def _collect_grounding_observations(
    source: str,
    connectors: dict[str, BaseConnector],
    query: str,
    semantic_yaml: str | None,
    enum_reference_payload: Any = None,
    max_enum_columns: int = 4,
) -> dict[str, list[str]]:
    """
    Collect observed DB values to ground LLM SQL generation.
    Includes:
    - values for columns used in WHERE filters
    - values for enum columns on primary table (when mappings are known)
    """
    table_name = _extract_primary_table_from_query(query or "")
    if not table_name:
        return {}
    observed: dict[str, list[str]] = {}
    filter_columns = _extract_simple_where_filter_columns(query or "")
    if filter_columns:
        observed.update(
            _fetch_distinct_filter_values(
                source=source,
                connectors=connectors,
                table_name=table_name,
                columns=filter_columns,
            )
        )
    by_col, by_table_col = _extract_enum_mappings(
        semantic_yaml,
        enum_reference_payload=enum_reference_payload,
    )
    table_map = (by_table_col.get(str(table_name).lower()) or {})
    enum_columns = [c for c in table_map.keys() if c][:max_enum_columns]
    for col in enum_columns:
        if col in observed:
            continue
        vals = _fetch_distinct_filter_values(
            source=source,
            connectors=connectors,
            table_name=table_name,
            columns=[col],
            max_values=20,
        ).get(col, [])
        if vals:
            observed[col] = vals
    # fallback: if no table-specific map, use globally unique enum columns in query filters
    if not observed and by_col:
        for col in filter_columns[:max_enum_columns]:
            if col in by_col:
                vals = _fetch_distinct_filter_values(
                    source=source,
                    connectors=connectors,
                    table_name=table_name,
                    columns=[col],
                    max_values=20,
                ).get(col, [])
                if vals:
                    observed[col] = vals
    return observed


def _should_self_feedback_retry(df: pd.DataFrame, query: str | None) -> bool:
    if not isinstance(df, pd.DataFrame):
        return False
    if df.empty:
        return True
    q = str(query or "").lower()
    if "count(" not in q and " sum(" not in q and " avg(" not in q:
        return False
    if len(df.index) != 1:
        return False
    numeric_values: list[float] = []
    for value in df.iloc[0].tolist():
        try:
            number = float(value)
        except Exception:
            continue
        if pd.isna(number):
            continue
        numeric_values.append(number)
    return bool(numeric_values) and all(v == 0 for v in numeric_values)


def _extract_simple_eq_string_filters(query: str) -> list[tuple[str, str]]:
    if not query:
        return []
    out: list[tuple[str, str]] = []
    for m in re.finditer(
        rf"(?P<col>{_SQL_COL_REF_PATTERN})\s*=\s*'(?P<value>[^']*)'",
        query,
        flags=re.IGNORECASE,
    ):
        col_ref = str(m.group("col") or "").strip()
        value = str(m.group("value") or "").strip()
        if not col_ref or not value:
            continue
        out.append((col_ref, value))
        if len(out) >= 6:
            break
    return out


def _fetch_filter_value_counts(
    source: str,
    connectors: dict[str, BaseConnector],
    table_name: str,
    col_name: str,
    max_values: int = 20,
) -> list[tuple[str, float]]:
    safe_table = re.sub(r"[^a-zA-Z0-9_\.]", "", table_name or "")
    safe_col = re.sub(r"[^a-zA-Z0-9_]", "", col_name or "")
    if not safe_table or not safe_col:
        return []
    probe_sql = (
        f"SELECT {safe_col} AS value, COUNT(*) AS cnt "
        f"FROM {safe_table} "
        f"WHERE {safe_col} IS NOT NULL "
        f"GROUP BY {safe_col} "
        f"ORDER BY cnt DESC "
        f"LIMIT {max_values};"
    )
    try:
        probe_df = run_query(source, probe_sql, connectors)
    except Exception:
        return []
    if probe_df.empty or "value" not in probe_df.columns:
        return []
    out: list[tuple[str, float]] = []
    for _, row in probe_df.iterrows():
        value = str(row.get("value") or "").strip()
        if not value:
            continue
        cnt_raw = row.get("cnt")
        try:
            cnt = float(cnt_raw)
        except Exception:
            cnt = 0.0
        out.append((value, cnt))
    return out


def _replace_filter_value(query: str, col_ref: str, old_value: str, new_value: str) -> str:
    if not query or not col_ref or old_value == new_value:
        return query
    col_key = _column_name_from_ref(col_ref)
    if not col_key:
        return query

    def _repl(match: re.Match[str]) -> str:
        m_col = str(match.group("col") or "").strip()
        m_val = str(match.group("value") or "").strip()
        if _column_name_from_ref(m_col) != col_key:
            return match.group(0)
        if m_val.lower() != old_value.lower():
            return match.group(0)
        escaped = new_value.replace("'", "''")
        return f"{m_col} = '{escaped}'"

    return re.sub(
        rf"(?P<col>{_SQL_COL_REF_PATTERN})\s*=\s*'(?P<value>[^']*)'",
        _repl,
        query,
        flags=re.IGNORECASE,
    )


def _result_signal_score(df: pd.DataFrame, query: str | None) -> float:
    if not isinstance(df, pd.DataFrame) or df.empty:
        return 0.0
    if _should_self_feedback_retry(df, query):
        return 0.0
    q = str(query or "").lower()
    if ("count(" in q or " sum(" in q or " avg(" in q) and len(df.index) == 1:
        score = 0.0
        for value in df.iloc[0].tolist():
            try:
                score += max(0.0, float(value))
            except Exception:
                continue
        return 1000.0 + score
    return float(len(df.index))


def _looks_unknown_only_case_output(df: pd.DataFrame, query: str | None) -> bool:
    if not isinstance(df, pd.DataFrame) or df.empty:
        return False
    q = str(query or "").lower()
    if " case " not in f" {q} ":
        return False
    if len(df.columns) != 1:
        return False
    col = df.columns[0]
    values = [str(v or "").strip().lower() for v in df[col].tolist() if str(v or "").strip()]
    if not values:
        return False
    unknown_tokens = {"unknown", "other", "others", "n/a", "na", "none", "null"}
    unknown_count = sum(1 for v in values if v in unknown_tokens)
    return (unknown_count / len(values)) >= 0.9


def _reinforce_with_probe_queries(
    source: str,
    connectors: dict[str, BaseConnector],
    query: str,
    current_df: pd.DataFrame,
    semantic_yaml: str | None,
    enum_reference_payload: Any = None,
) -> tuple[pd.DataFrame, str] | None:
    table_name = _extract_primary_table_from_query(query or "")
    filters = _extract_simple_eq_string_filters(query or "")
    if not table_name or not filters:
        return None
    by_col, by_table_col = _extract_enum_mappings(semantic_yaml, enum_reference_payload=enum_reference_payload)
    primary_table = (table_name or "").lower()

    base_score = _result_signal_score(current_df, query)
    best_df = current_df
    best_query = query
    best_score = base_score
    attempts = 0

    for col_ref, raw_value in filters:
        col_name = _column_name_from_ref(col_ref)
        if not col_name:
            continue
        candidates: list[str] = []
        mapped_code = _resolve_enum_code_for_value(col_ref, raw_value, by_col, by_table_col, primary_table)
        if mapped_code:
            candidates.append(str(mapped_code))
        for value, cnt in _fetch_filter_value_counts(source, connectors, table_name, col_name):
            if cnt <= 0:
                continue
            if value not in candidates:
                candidates.append(value)
            if len(candidates) >= 6:
                break

        for candidate in candidates:
            trial_query = _replace_filter_value(query, col_ref, raw_value, candidate)
            if trial_query.strip() == query.strip():
                continue
            trial_query = _rewrite_enum_filters_to_codes(
                trial_query,
                semantic_yaml,
                enum_reference_payload=enum_reference_payload,
            ) or trial_query
            trial_query = _rewrite_enum_case_branches_to_codes(
                trial_query,
                semantic_yaml,
                enum_reference_payload=enum_reference_payload,
            ) or trial_query
            trial_query = _inject_enum_case_columns(
                trial_query,
                semantic_yaml,
                source,
                enum_reference_payload=enum_reference_payload,
            )
            attempts += 1
            if attempts > 12:
                break
            try:
                trial_df = run_query(source, trial_query, connectors)
            except Exception:
                continue
            trial_score = _result_signal_score(trial_df, trial_query)
            if trial_score > best_score:
                best_df = trial_df
                best_query = trial_query
                best_score = trial_score
        if attempts > 12:
            break

    if best_score > base_score:
        return best_df, best_query
    return None


def _self_refine_query_from_observed_values(
    user_question: str,
    source: str,
    current_query: str,
    semantic_yaml: str | None,
    observed_values: dict[str, list[str]],
    generation_instructions: str | None = None,
) -> str | None:
    if not current_query or not observed_values:
        return None
    schema_context = get_semantic_context(semantic_yaml, generation_instructions=generation_instructions)
    system = """You repair SQL when the first query returns poor/empty results.
Rules:
- Keep same intent and output shape.
- Use actual observed database values for filtered columns when needed.
- If enum mappings exist, use mapped codes in filters.
- Return ONLY a JSON object: {"query":"..."}."""
    user = (
        f"Source: {source}\n\n"
        f"{schema_context}\n\n"
        f"User question: {user_question}\n\n"
        f"Current SQL:\n{current_query}\n\n"
        f"Observed values for filter columns:\n{json.dumps(observed_values, ensure_ascii=False)}\n\n"
        "Rewrite SQL to better match observed values and intent. Respond JSON only."
    )
    try:
        response = _call_llm(system, user)
    except Exception:
        return None
    response = re.sub(r"^```(?:json)?\s*", "", response)
    response = re.sub(r"\s*```\s*$", "", response)
    try:
        payload = json.loads(response)
    except Exception:
        return None
    repaired_query = str((payload or {}).get("query") or "").strip()
    if not repaired_query or repaired_query == current_query.strip():
        return None
    return repaired_query


def plan_query(
    user_question: str,
    connectors: dict[str, BaseConnector],
    semantic_yaml: str | None = None,
    generation_instructions: str | None = None,
) -> dict[str, Any]:
    """
    Ask the LLM to choose a source and generate SQL from the user question
    using the semantic layer. Returns {"source": "...", "query": "..."}.
    semantic_yaml: optional YAML string (e.g. from API); if None, loads from file.
    """
    schema_context = get_semantic_context(semantic_yaml, generation_instructions=generation_instructions)
    available = list(connectors.keys())
    if not available:
        return {"source": None, "query": None, "reason": "No data sources configured."}

    system = """You are an analytics assistant. Given a description of available data sources and tables (with column meanings in natural language), you output a JSON object with:
- "source": one of the available source ids (e.g. postgres, mysql, bigquery)
- "query": a single read-only SQL query that answers the user's question. Use only the tables and columns described.
For PostgreSQL/MySQL use standard SQL and table names as given (e.g. "sales").
For BigQuery use fully qualified names: `dataset.table` (e.g. `analytics.daily_metrics`).
If semantic context includes enum mappings (e.g., "mapping: 100=ACTIVE"), use enum codes exactly as defined.
Do not invent enum values (e.g., 0/1/2) when mappings provide different codes.
Use enum codes in WHERE/JOIN filters.
Human-readable labels should be produced only in SELECT output (e.g. CASE) when useful.
Output only the JSON object, no markdown or explanation."""

    user = f"""Available sources: {available}

{schema_context}

User question: {user_question}

Respond with exactly one JSON object: {{"source": "<source_id>", "query": "<sql>"}}"""

    response = _call_llm(system, user)
    # Strip markdown code block if present
    response = re.sub(r"^```(?:json)?\s*", "", response)
    response = re.sub(r"\s*```\s*$", "", response)
    try:
        plan = json.loads(response)
        return plan
    except json.JSONDecodeError:
        return {"source": available[0], "query": None, "reason": f"Could not parse plan: {response[:200]}"}


def analyze_results(user_question: str, df: pd.DataFrame, query: str) -> str:
    """Generate metrics summary and deep-dive analysis from the query result."""
    if df.empty:
        data_preview = "(No rows returned)"
    else:
        data_preview = df.head(100).to_csv(index=False)

    system = """You are an analytics expert. Given the user's business question, the SQL that was run, and the result data (CSV), provide:
1. **Metrics**: Key numbers and aggregates the user should see (bullet list or short table).
2. **Deep-dive analysis**: A short narrative that explains what the data shows, trends, and what it means for the business. Be concise but insightful."""

    user = f"""User question: {user_question}

SQL executed:
{query}

Result data (CSV):
{data_preview}

Provide metrics and deep-dive analysis as described."""

    return _call_llm(system, user, model="gpt-4o")


def ask(
    user_question: str,
    connectors: dict[str, BaseConnector] | None = None,
    semantic_yaml: str | None = None,
    generation_instructions: str | None = None,
    enum_reference_payload: Any = None,
) -> dict[str, Any]:
    """
    Main entry: answer a business question with metrics and analysis.
    Returns {"metrics_df": DataFrame, "analysis": str, "query": str, "error": str or None}.
    semantic_yaml: optional; if provided (e.g. from API), use it instead of file.
    """
    connectors = connectors or _get_connectors()
    plan = plan_query(
        user_question,
        connectors,
        semantic_yaml=semantic_yaml,
        generation_instructions=generation_instructions,
    )

    source = plan.get("source")
    query = plan.get("query")
    if not source or not query:
        return {
            "metrics_df": pd.DataFrame(),
            "analysis": plan.get("reason", "Could not generate a query."),
            "query": None,
            "error": "no_query",
        }

    original_query = query
    grounding_observations: dict[str, list[str]] = {}
    query = _rewrite_enum_filters_to_codes(query, semantic_yaml, enum_reference_payload=enum_reference_payload) or query
    query = _rewrite_enum_case_branches_to_codes(query, semantic_yaml, enum_reference_payload=enum_reference_payload) or query
    query = _rewrite_enum_case_select_exprs(
        query,
        semantic_yaml,
        source,
        enum_reference_payload=enum_reference_payload,
    ) or query
    query = _rewrite_distinct_enum_case_to_raw_alias(query) or query
    # Grounding loop: probe observed DB values and refine SQL using those observations.
    # User preference: accuracy over cost.
    for _ in range(2):
        observed_values = _collect_grounding_observations(
            source=source,
            connectors=connectors,
            query=query,
            semantic_yaml=semantic_yaml,
            enum_reference_payload=enum_reference_payload,
        )
        if not observed_values:
            break
        grounding_observations = observed_values
        refined_query = _self_refine_query_from_observed_values(
            user_question=user_question,
            source=source,
            current_query=query,
            semantic_yaml=semantic_yaml,
            observed_values=observed_values,
            generation_instructions=generation_instructions,
        )
        if not refined_query or refined_query.strip() == query.strip():
            break
        query = refined_query
        query = _rewrite_enum_filters_to_codes(query, semantic_yaml, enum_reference_payload=enum_reference_payload) or query
        query = _rewrite_enum_case_branches_to_codes(query, semantic_yaml, enum_reference_payload=enum_reference_payload) or query
        query = _rewrite_enum_case_select_exprs(
            query,
            semantic_yaml,
            source,
            enum_reference_payload=enum_reference_payload,
        ) or query
        query = _rewrite_distinct_enum_case_to_raw_alias(query) or query
    query_to_run = _inject_enum_case_columns(
        query,
        semantic_yaml,
        source,
        enum_reference_payload=enum_reference_payload,
    )
    enum_labels_resolved = bool(query_to_run and query_to_run != original_query)
    last_error: Exception | None = None
    failed_query = query_to_run or query
    try:
        df = run_query(source, query_to_run, connectors)
        query = query_to_run
    except Exception as e:
        last_error = e
        # Fallback to original SQL in case enum projection rewrite breaks a dialect edge-case.
        if query_to_run and query_to_run != query:
            try:
                df = run_query(source, query, connectors)
                enum_labels_resolved = False
            except Exception:
                failed_query = query
        else:
            failed_query = query
        if last_error is not None:
            try:
                repaired = _attempt_schema_mismatch_repair(
                    failed_query=failed_query,
                    error=last_error,
                    connectors=connectors,
                    source=source,
                    semantic_yaml=semantic_yaml,
                )
                if repaired is not None:
                    df, repaired_query = repaired
                    query = repaired_query
                    enum_labels_resolved = False
                else:
                    raise last_error
            except Exception as repair_error:
                return {
                    "metrics_df": pd.DataFrame(),
                    "analysis": f"Query failed: {repair_error!s}",
                    "query": failed_query,
                    "error": "query_failed",
                }
    needs_refine_retry = isinstance(df, pd.DataFrame) and (
        _should_self_feedback_retry(df, query) or _looks_unknown_only_case_output(df, query)
    )
    if needs_refine_retry:
        # Deterministic first: force enum CASE correction and retry once.
        corrected_case_query = _rewrite_enum_case_branches_to_codes(
            query,
            semantic_yaml,
            enum_reference_payload=enum_reference_payload,
        ) or query
        corrected_case_query = _rewrite_enum_case_select_exprs(
            corrected_case_query,
            semantic_yaml,
            source,
            enum_reference_payload=enum_reference_payload,
        ) or corrected_case_query
        corrected_case_query = _rewrite_distinct_enum_case_to_raw_alias(corrected_case_query) or corrected_case_query
        if corrected_case_query.strip() != str(query or "").strip():
            corrected_case_query = _inject_enum_case_columns(
                corrected_case_query,
                semantic_yaml,
                source,
                enum_reference_payload=enum_reference_payload,
            )
            try:
                corrected_df = run_query(source, corrected_case_query, connectors)
                if isinstance(corrected_df, pd.DataFrame) and not _looks_unknown_only_case_output(corrected_df, corrected_case_query):
                    df = corrected_df
                    query = corrected_case_query
            except Exception:
                pass

    needs_refine_retry = isinstance(df, pd.DataFrame) and (
        _should_self_feedback_retry(df, query) or _looks_unknown_only_case_output(df, query)
    )
    if needs_refine_retry:
        table_name = _extract_primary_table_from_query(query or "")
        filter_columns = _extract_simple_where_filter_columns(query or "")
        observed_values = _fetch_distinct_filter_values(
            source=source,
            connectors=connectors,
            table_name=table_name or "",
            columns=filter_columns,
        )
        if observed_values:
            refined_query = _self_refine_query_from_observed_values(
                user_question=user_question,
                source=source,
                current_query=query,
                semantic_yaml=semantic_yaml,
                observed_values=observed_values,
                generation_instructions=generation_instructions,
            )
            if refined_query:
                refined_query = _rewrite_enum_filters_to_codes(
                    refined_query,
                    semantic_yaml,
                    enum_reference_payload=enum_reference_payload,
                ) or refined_query
                refined_query = _rewrite_enum_case_branches_to_codes(
                    refined_query,
                    semantic_yaml,
                    enum_reference_payload=enum_reference_payload,
                ) or refined_query
                refined_query_to_run = _inject_enum_case_columns(
                    refined_query,
                    semantic_yaml,
                    source,
                    enum_reference_payload=enum_reference_payload,
                )
                try:
                    refined_df = run_query(source, refined_query_to_run, connectors)
                    if isinstance(refined_df, pd.DataFrame) and not refined_df.empty:
                        df = refined_df
                        query = refined_query_to_run
                except Exception:
                    pass
        if _should_self_feedback_retry(df, query) or _looks_unknown_only_case_output(df, query):
            reinforced = _reinforce_with_probe_queries(
                source=source,
                connectors=connectors,
                query=query,
                current_df=df,
                semantic_yaml=semantic_yaml,
                enum_reference_payload=enum_reference_payload,
            )
            if reinforced is not None:
                df, query = reinforced

    df, auto_augmented = _augment_df_with_enum_labels(
        df,
        semantic_yaml,
        enum_reference_payload=enum_reference_payload,
        query=query,
    )
    enum_labels_resolved = bool(enum_labels_resolved or auto_augmented)
    analysis = analyze_results(user_question, df, query)
    return {
        "metrics_df": df,
        "analysis": analysis,
        "query": query,
        "error": None,
        "enum_labels_resolved": enum_labels_resolved,
        "grounding_observations": grounding_observations,
    }
