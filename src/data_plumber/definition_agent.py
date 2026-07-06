"""
Agent 1: Draft semantic layer YAML from DB schema + optional user description in natural language.
User verifies/edits the result before it is saved and used by the query agent.
"""

import re
from typing import Any


def _call_llm(system: str, user: str, model: str = "gpt-4o-mini") -> str:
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


def draft_semantic_layer(
    source_type: str,
    source_id: str,
    schema: list[dict[str, Any]],
    user_description: str | None = None,
) -> str:
    """
    From raw schema (list of {table, columns: [{name, type}]} or {dataset, table, columns})
    and optional user description in natural language, return a draft semantic_layer YAML string.
    """
    prompt = build_semantic_layer_prompt(source_type, source_id, schema, user_description=user_description)
    out = _call_llm(prompt["system"], prompt["user"])
    return _strip_yaml_fence(out)


def draft_semantic_layer_with_trace(
    source_type: str,
    source_id: str,
    schema: list[dict[str, Any]],
    user_description: str | None = None,
    model: str = "gpt-4o-mini",
) -> dict[str, Any]:
    """
    Same as draft_semantic_layer, but also returns request/response trace for UI observability.
    """
    prompt = build_semantic_layer_prompt(source_type, source_id, schema, user_description=user_description)
    out = _call_llm(prompt["system"], prompt["user"], model=model)
    cleaned = _strip_yaml_fence(out)
    return {
        "yaml": cleaned,
        "request": {"model": model, "system": prompt["system"], "user": prompt["user"]},
        "response_raw": out,
    }


def refine_semantic_layer_with_feedback(
    source_type: str,
    source_id: str,
    schema: list[dict[str, Any]],
    current_yaml: str,
    failing_cases: list[dict[str, Any]],
    user_description: str | None = None,
    model: str = "gpt-4o-mini",
) -> dict[str, Any]:
    """
    Repair an existing semantic YAML using failing validation feedback.
    Returns revised YAML plus request/response trace.
    """
    schema_text = _format_schema_for_prompt(schema, source_type)
    failures: list[str] = []
    for idx, case in enumerate(failing_cases, start=1):
        assertions = case.get("assertions") or []
        failed_assertions = [a for a in assertions if not a.get("passed")]
        assertion_text = "; ".join(f"{a.get('name')}: {a.get('detail')}" for a in failed_assertions) or "n/a"
        failures.append(
            "\n".join([
                f"{idx}. name: {case.get('name', 'unknown')}",
                f"   question: {case.get('question', '')}",
                f"   query: {case.get('query') or 'none'}",
                f"   error: {case.get('error') or 'none'}",
                f"   failed_assertions: {assertion_text}",
            ])
        )

    system = """You are a semantic layer repair assistant.
You receive a YAML semantic model and validation failures from NL->SQL checks.
Revise ONLY what is needed so those questions can be answered correctly.

Rules:
- Output valid YAML only. No markdown, no prose.
- Preserve source/table/column technical identifiers exactly (name/schema/dataset/source fields).
- Improve table/column descriptions, aliases, and enum values when useful.
- Do not invent tables or columns that are not in the provided schema.
- Keep the YAML shape compatible with the existing semantic layer format."""

    user = f"""Source type: {source_type} (source_id: {source_id})

Database schema:
{schema_text}

Current semantic YAML:
{current_yaml}

Validation failures to fix:
{chr(10).join(failures)}
"""
    if user_description:
        user += f"\nUser data context:\n{user_description}\n"
    user += "\nReturn revised semantic layer YAML only."

    out = _call_llm(system, user, model=model)
    cleaned = _strip_yaml_fence(out)
    return {
        "yaml": cleaned,
        "request": {"model": model, "system": system, "user": user},
        "response_raw": out,
    }


def build_semantic_layer_prompt(
    source_type: str,
    source_id: str,
    schema: list[dict[str, Any]],
    user_description: str | None = None,
) -> dict[str, str]:
    schema_text = _format_schema_for_prompt(schema, source_type)
    system = """You are a data modeling assistant. You help users define their data in plain language so an analytics AI can understand it.

Given a database schema (tables and columns with types), and optionally the user's own description of what their data means, you produce a YAML document for a "semantic layer".

Rules:
- Output valid YAML only. No markdown code fence, no explanation before or after.
- Include a "sources" section with one entry: id (e.g. postgres or bigquery), type, and a short description.
- Include a "tables" section. Each table has: source (the source id), name, and for BigQuery also "dataset". If schema name is provided in input (e.g. PostgreSQL), include "schema". Then "description" (one sentence in business terms), and "columns" as a list of { name, description }.
- If schema input includes known enum values for a column, include them in YAML as `enum: [value1, value2, ...]` for that column.
- If schema input includes enum code-to-label mapping, include it in YAML as `enum_mapping: {"code":"label", ...}` and also mention label meaning briefly in the column description.
- For each column, write a short natural-language description of what it means (e.g. "Total revenue in USD", "Customer unique identifier"). Use the column name and type to infer meaning; if the user provided context, use it.
- Keep descriptions concise and business-friendly."""

    user = f"""Source type: {source_type} (source_id: {source_id})

Schema:
{schema_text}
"""
    if user_description:
        user += f"\nUser's description of their data (use this to guide column/table descriptions):\n{user_description}"

    user += "\n\nProduce the semantic layer YAML now (YAML only, no markdown)."

    return {"system": system, "user": user}


def _format_schema_for_prompt(schema: list[dict[str, Any]], source_type: str) -> str:
    lines = []
    for t in schema:
        if "dataset" in t:
            lines.append(f"Table: {t['dataset']}.{t['table']}")
        elif "schema" in t and t.get("schema"):
            lines.append(f"Table: {t['schema']}.{t['table']}")
        else:
            lines.append(f"Table: {t['table']}")
        for c in t.get("columns", []):
            enum_values = c.get("enum")
            enum_mapping = c.get("enum_mapping") if isinstance(c.get("enum_mapping"), dict) else None
            if enum_values and enum_mapping:
                enum_text = ", ".join(str(v) for v in enum_values[:20])
                mapping_items = list(enum_mapping.items())[:20]
                mapping_text = ", ".join(f"{k}={v}" for k, v in mapping_items)
                lines.append(
                    f"  - {c['name']} ({c.get('type', '')}) | enum values: {enum_text} | enum mapping: {mapping_text}"
                )
            elif enum_values:
                enum_text = ", ".join(str(v) for v in enum_values[:20])
                lines.append(f"  - {c['name']} ({c.get('type', '')}) | enum values: {enum_text}")
            else:
                lines.append(f"  - {c['name']} ({c.get('type', '')})")
        lines.append("")
    return "\n".join(lines)


def _strip_yaml_fence(text: str) -> str:
    cleaned = re.sub(r"^```(?:yaml|yml)?\s*", "", text)
    cleaned = re.sub(r"\s*```\s*$", "", cleaned)
    return cleaned.strip()
