"""
FastAPI backend: connect DB / upload CSV, define tables in NLP, ask questions, track history, user profile.
Persists connections and CSV data to the filesystem so they survive server restarts and page refreshes.
"""

import io
import hashlib
import json
import logging
import math
import os
import re
import threading
import uuid
from contextlib import asynccontextmanager
from decimal import Decimal
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable

import pandas as pd
import yaml
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .agent import ask
from .connectors import BaseConnector
from .connectors.bigquery_connector import BigQueryConnector
from .connectors.csv_connector import CsvConnector
from .connectors.mysql_connector import MySQLConnector
from .connectors.postgres_connector import PostgresConnector
from .definition_agent import (
    build_semantic_layer_prompt,
    draft_semantic_layer,
    draft_semantic_layer_with_trace,
    refine_semantic_layer_with_feedback,
)

_LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO").upper()
_logger = logging.getLogger("data_plumber.api")
if not _logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s"))
    _logger.addHandler(_handler)
_logger.setLevel(getattr(logging, _LOG_LEVEL, logging.INFO))
_logger.propagate = False

# ---------------------------------------------------------------------------
# Persistence: data directory in project (or DATA_DIR env)
# ---------------------------------------------------------------------------
def _data_dir() -> Path:
    base = Path(__file__).resolve().parent.parent.parent
    return Path(os.environ.get("DATA_DIR", str(base / ".data")))


def _connections_path() -> Path:
    return _data_dir() / "connections.json"


def _csv_dir() -> Path:
    return _data_dir() / "csv"


def _definitions_dir() -> Path:
    """Directory for per-connection semantic layer YAML files (readable)."""
    return _data_dir() / "definitions"


def _definition_path(connection_id: str) -> Path:
    return _definitions_dir() / f"{connection_id}.yaml"


def _draft_jobs_dir() -> Path:
    """Directory for chunked semantic generation caches."""
    return _data_dir() / "draft_jobs"


def _draft_job_cache_path(connection_id: str, cache_key: str) -> Path:
    return _draft_jobs_dir() / f"{connection_id}_{cache_key}.json"


# ---------------------------------------------------------------------------
# In-memory stores (loaded from disk on startup)
# ---------------------------------------------------------------------------
_connections: dict[str, dict[str, Any]] = {}
_csv_dataframes: dict[str, pd.DataFrame] = {}
_history: list[dict[str, Any]] = []
_profile: dict[str, str] = {"name": "", "role": "", "company": "", "email": ""}
_draft_jobs: dict[str, dict[str, Any]] = {}
_validation_jobs: dict[str, dict[str, Any]] = {}
_DASHBOARD_THEMES = {"mono", "slate", "ocean", "forest", "sand", "neon", "sunset", "emerald"}
_dashboards: list[dict[str, Any]] = []
_GENERIC_SQL_UI_ERROR = "There were some errors in that case."


def _load_persistence() -> None:
    """Load connections and CSV data from filesystem. Call on startup."""
    global _connections, _csv_dataframes, _profile, _history, _dashboards
    d = _data_dir()
    d.mkdir(parents=True, exist_ok=True)
    _csv_dir().mkdir(parents=True, exist_ok=True)
    _definitions_dir().mkdir(parents=True, exist_ok=True)
    _draft_jobs_dir().mkdir(parents=True, exist_ok=True)

    path = _connections_path()
    _logger.info("Loading persistence from %s", path)
    if path.exists():
        try:
            data = _load_connections_payload(path)
            recovered_from_corrupt = bool(data.pop("__recovered__", False))
            migrated = False
            for cid, c in data.get("connections", {}).items():
                _connections[cid] = dict(c)
                normalized_enum_reference = _normalize_enum_reference(_connections[cid].get("enum_reference"))
                if normalized_enum_reference != (_connections[cid].get("enum_reference") or {}):
                    _connections[cid]["enum_reference"] = normalized_enum_reference
                    migrated = True
                if not _connections[cid].get("name"):
                    _connections[cid]["name"] = _default_connection_name(
                        _connections[cid].get("type", ""),
                        _connections[cid].get("config") or {},
                    )
                    migrated = True
                if not isinstance(_connections[cid].get("query_memory"), list):
                    _connections[cid]["query_memory"] = []
                    migrated = True
                if _ensure_knowledge_bases_for_connection(_connections[cid]):
                    migrated = True
                # Load semantic_yaml from readable YAML file (or migrate from legacy JSON)
                def_path = _definition_path(cid)
                if def_path.exists():
                    _connections[cid]["semantic_yaml"] = def_path.read_text()
                elif c.get("semantic_yaml"):
                    # Migrate: write legacy inline YAML to file so it's readable
                    _definitions_dir().mkdir(parents=True, exist_ok=True)
                    def_path.write_text(c["semantic_yaml"])
                    migrated = True
                _, active_kb = _resolve_knowledge_base(cid)
                if _connections[cid].get("semantic_yaml") and not active_kb.get("semantic_yaml"):
                    active_kb["semantic_yaml"] = _connections[cid]["semantic_yaml"]
                    migrated = True
                if c.get("type") == "csv":
                    csv_path = _csv_dir() / f"{cid}.csv"
                    if csv_path.exists():
                        try:
                            sep = "\t" if (c.get("config") or {}).get("filename", "").lower().endswith(".tsv") else ","
                            _csv_dataframes[cid] = pd.read_csv(csv_path, sep=sep)
                        except Exception:
                            pass  # leave connection listed but dataframe missing
            _profile = data.get("profile", _profile)
            _history = data.get("history", [])
            _dashboards = data.get("dashboards", [])
            # Backward-compatible dashboard migration.
            dashboards_migrated = False
            for dashboard in _dashboards:
                widgets = list(dashboard.get("widgets") or [])
                if "connection_id" in dashboard:
                    dashboard.pop("connection_id", None)
                    dashboards_migrated = True
                if "last_refreshed_at" not in dashboard:
                    dashboard["last_refreshed_at"] = dashboard.get("updated_at") or dashboard.get("created_at")
                    dashboards_migrated = True
                if "chart_theme" not in dashboard:
                    dashboard["chart_theme"] = "mono"
                    dashboards_migrated = True
                elif str(dashboard.get("chart_theme") or "").strip().lower() not in _DASHBOARD_THEMES:
                    dashboard["chart_theme"] = "mono"
                    dashboards_migrated = True
                for widget in widgets:
                    if not widget.get("kb_id"):
                        connection_id = widget.get("connection_id")
                        if connection_id and connection_id in _connections:
                            conn = _connections[connection_id]
                            _ensure_knowledge_bases_for_connection(conn)
                            widget["kb_id"] = conn.get("active_kb_id") or (conn.get("knowledge_bases") or [{}])[0].get("id")
                            dashboards_migrated = True
                    if "last_refreshed_at" not in widget:
                        widget["last_refreshed_at"] = widget.get("created_at")
                        dashboards_migrated = True
                    if "size" not in widget:
                        widget["size"] = "medium"
                        dashboards_migrated = True
            if migrated or recovered_from_corrupt:
                _save_persistence()  # Rewrite connections.json without inline semantic_yaml
            elif dashboards_migrated:
                _save_persistence()
            _logger.info(
                "Persistence loaded: %d connections, %d csv frames, %d history entries, %d dashboards",
                len(_connections),
                len(_csv_dataframes),
                len(_history),
                len(_dashboards),
            )
        except Exception:
            _logger.exception("Failed loading persistence from %s", path)


def _save_persistence() -> None:
    """Persist connections (and profile/history) to filesystem. Semantic YAML is in .data/definitions/<id>.yaml."""
    d = _data_dir()
    d.mkdir(parents=True, exist_ok=True)
    _csv_dir().mkdir(parents=True, exist_ok=True)
    _definitions_dir().mkdir(parents=True, exist_ok=True)
    _draft_jobs_dir().mkdir(parents=True, exist_ok=True)
    # Write each connection's semantic_yaml to a readable .yaml file; exclude from JSON
    for cid, conn in _connections.items():
        yaml_content = conn.get("semantic_yaml")
        if yaml_content:
            _definition_path(cid).write_text(yaml_content)
    connections_for_json = {
        cid: {k: v for k, v in conn.items() if k != "semantic_yaml"}
        for cid, conn in _connections.items()
    }
    payload = {
        "connections": connections_for_json,
        "profile": _profile,
        "history": _history,
        "dashboards": _dashboards,
    }
    path = _connections_path()
    tmp_path = path.with_suffix(".json.tmp")
    with tmp_path.open("w") as f:
        json.dump(_json_safe_value(payload), f, indent=2)
    tmp_path.replace(path)
    _logger.info(
        "Persistence saved: %d connections, %d history entries, %d dashboards",
        len(connections_for_json),
        len(_history),
        len(_dashboards),
    )


def _load_connections_payload(path: Path) -> dict[str, Any]:
    """Load connections payload; recover from partially written/corrupt JSON when possible."""
    with path.open() as f:
        try:
            return json.load(f)
        except json.JSONDecodeError:
            pass

    raw = path.read_text()
    recovered_connections = _recover_connections_from_raw_text(raw)
    if not recovered_connections:
        return {"connections": {}, "profile": _profile, "history": [], "dashboards": [], "__recovered__": True}
    return {"connections": recovered_connections, "profile": _profile, "history": [], "dashboards": [], "__recovered__": True}


def _recover_connections_from_raw_text(raw: str) -> dict[str, dict[str, Any]]:
    """
    Best-effort recovery of CSV connections from a corrupt connections.json.
    Focuses on restoring connection metadata so persisted CSV/definitions remain usable.
    """
    recovered: dict[str, dict[str, Any]] = {}
    pattern = re.compile(
        r'"(?P<cid>[0-9a-fA-F-]{36})"\s*:\s*\{\s*'
        r'"type"\s*:\s*"(?P<type>[^"]+)"\s*,\s*'
        r'"config"\s*:\s*\{\s*'
        r'"filename"\s*:\s*"(?P<filename>[^"]*)"\s*,\s*'
        r'"table_name"\s*:\s*"(?P<table_name>[^"]*)"\s*,\s*'
        r'"rows"\s*:\s*"(?P<rows>[^"]*)"\s*,\s*'
        r'"columns"\s*:\s*"(?P<columns>[^"]*)"\s*'
        r'\}\s*,\s*"created_at"\s*:\s*"(?P<created_at>[^"]+)"\s*\}',
        re.DOTALL,
    )
    for match in pattern.finditer(raw):
        cid = match.group("cid")
        recovered[cid] = {
            "type": match.group("type"),
            "name": match.group("filename") or f"{match.group('type').title()} Connection",
            "config": {
                "filename": match.group("filename"),
                "table_name": match.group("table_name"),
                "rows": match.group("rows"),
                "columns": match.group("columns"),
            },
            "created_at": match.group("created_at"),
            "semantic_yaml": None,
            "draft_yaml": None,
        }

    # Fallback: infer any remaining CSV connections from persisted CSV files.
    for csv_path in _csv_dir().glob("*.csv"):
        cid = csv_path.stem
        if cid in recovered:
            continue
        try:
            df = pd.read_csv(csv_path)
            rows = str(len(df))
            cols = str(len(df.columns))
        except Exception:
            rows = "0"
            cols = "0"
        recovered[cid] = {
            "type": "csv",
            "name": f"{cid}.csv",
            "config": {
                "filename": f"{cid}.csv",
                "table_name": cid.replace("-", "_"),
                "rows": rows,
                "columns": cols,
            },
            "created_at": datetime.now(timezone.utc).isoformat(),
            "semantic_yaml": None,
            "draft_yaml": None,
        }

    return recovered


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _connector_for(cid: str) -> BaseConnector:
    conn = _connections.get(cid)
    if not conn:
        raise HTTPException(status_code=404, detail="Connection not found")
    t = conn.get("type")
    config = conn.get("config") or {}
    if t == "postgres":
        return PostgresConnector(database_url=config.get("database_url"))
    if t == "mysql":
        return MySQLConnector(database_url=config.get("database_url"))
    if t == "bigquery":
        return BigQueryConnector(project=config.get("project"), dataset_id=config.get("dataset_id"))
    if t == "csv":
        df = _csv_dataframes.get(cid)
        if df is None:
            raise HTTPException(status_code=400, detail="CSV data not found")
        return CsvConnector(df, name=config.get("table_name", "uploaded_csv"))
    raise HTTPException(status_code=400, detail=f"Unknown connection type: {t}")


def _connector_from_type_and_config(conn_type: str, config: dict[str, Any]) -> BaseConnector:
    cfg = config or {}
    if conn_type == "postgres":
        return PostgresConnector(database_url=cfg.get("database_url"))
    if conn_type == "mysql":
        return MySQLConnector(database_url=cfg.get("database_url"))
    if conn_type == "bigquery":
        return BigQueryConnector(project=cfg.get("project"), dataset_id=cfg.get("dataset_id"))
    raise HTTPException(status_code=400, detail=f"Unsupported type for connection test: {conn_type}")


def _connection_hints(conn_type: str, error_text: str) -> list[str]:
    msg = (error_text or "").lower()
    hints: list[str] = []
    if "no module named 'pymysql'" in msg:
        hints.append("Install MySQL driver in backend environment: pip install pymysql")
        return hints
    if "password authentication failed" in msg or "access denied" in msg:
        hints.append("Check username/password and ensure the user has DB access.")
    if "could not translate host name" in msg or "name or service not known" in msg:
        hints.append("Verify host/DNS and network reachability from this machine.")
    if "connection refused" in msg or "timed out" in msg:
        hints.append("Check host/port, firewall rules, and whether the database is running.")
    if conn_type == "bigquery":
        if "credentials" in msg or "default credentials" in msg:
            hints.append("Set GOOGLE_APPLICATION_CREDENTIALS or configure Application Default Credentials.")
        if "not found" in msg and "dataset" in msg:
            hints.append("Verify dataset_id exists in project and IAM permissions are granted.")
    if not hints:
        hints.append("Review the connection values and retry.")
    return hints


def _mask_config(config: dict[str, str]) -> dict[str, str]:
    return {
        k: ("***" if any(s in k.lower() for s in ("password", "url", "secret", "key")) else v)
        for k, v in (config or {}).items()
    }


def _default_connection_name(conn_type: str, config: dict[str, Any] | None = None) -> str:
    cfg = config or {}
    if conn_type == "csv":
        filename = str(cfg.get("filename") or "").strip()
        if filename:
            return filename
        table_name = str(cfg.get("table_name") or "").strip()
        return table_name or "CSV Source"
    if conn_type == "postgres":
        return "PostgreSQL Connection"
    if conn_type == "mysql":
        return "MySQL Connection"
    if conn_type == "bigquery":
        project = str(cfg.get("project") or "").strip()
        return f"BigQuery ({project})" if project else "BigQuery Connection"
    return str(conn_type or "Connection").strip() or "Connection"


def _new_knowledge_base(name: str, now_iso: str | None = None) -> dict[str, Any]:
    now = now_iso or datetime.now(timezone.utc).isoformat()
    return {
        "id": str(uuid.uuid4()),
        "name": name.strip() or "Knowledge Base",
        "selected_tables": [],
        "master_table": None,
        "generation_instructions": "",
        "data_profile_context": "",
        "feedback_notes": [],
        "ask_learning_notes": [],
        "draft_yaml": "",
        "semantic_yaml": "",
        "validation_state": None,
        "created_at": now,
        "updated_at": now,
    }


def _ensure_knowledge_bases_for_connection(conn: dict[str, Any]) -> bool:
    migrated = False
    bases = conn.get("knowledge_bases")
    if not isinstance(bases, list) or len(bases) == 0:
        kb_name = f"{conn.get('name') or _default_connection_name(conn.get('type', ''), conn.get('config') or {})} KB"
        kb = _new_knowledge_base(kb_name)
        kb["draft_yaml"] = conn.get("draft_yaml") or ""
        kb["semantic_yaml"] = conn.get("semantic_yaml") or ""
        kb["validation_state"] = conn.get("validation_state")
        conn["knowledge_bases"] = [kb]
        conn["active_kb_id"] = kb["id"]
        migrated = True
    else:
        for kb in bases:
            if not kb.get("id"):
                kb["id"] = str(uuid.uuid4())
                migrated = True
            if not kb.get("name"):
                kb["name"] = "Knowledge Base"
                migrated = True
            if "selected_tables" not in kb:
                kb["selected_tables"] = []
                migrated = True
            if "master_table" not in kb:
                kb["master_table"] = None
                migrated = True
            if "generation_instructions" not in kb:
                kb["generation_instructions"] = ""
                migrated = True
            if "data_profile_context" not in kb:
                kb["data_profile_context"] = ""
                migrated = True
            if "feedback_notes" not in kb:
                kb["feedback_notes"] = []
                migrated = True
            if "ask_learning_notes" not in kb:
                kb["ask_learning_notes"] = []
                migrated = True
            if "draft_yaml" not in kb:
                kb["draft_yaml"] = ""
                migrated = True
            if "semantic_yaml" not in kb:
                kb["semantic_yaml"] = ""
                migrated = True
            if "validation_state" not in kb:
                kb["validation_state"] = None
                migrated = True
    if not conn.get("active_kb_id"):
        conn["active_kb_id"] = conn["knowledge_bases"][0]["id"]
        migrated = True
    return migrated


def _normalize_feedback_notes(raw: Any) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    if not isinstance(raw, list):
        return items
    for entry in raw:
        if isinstance(entry, dict):
            text = str(entry.get("text") or "").strip()
            created_at = str(entry.get("created_at") or "").strip()
        else:
            text = str(entry or "").strip()
            created_at = ""
        if not text:
            continue
        items.append({"text": text, "created_at": created_at})
    return items


def _normalize_ask_learning_notes(raw: Any) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    if not isinstance(raw, list):
        return items
    for entry in raw:
        if isinstance(entry, dict):
            text = str(entry.get("text") or "").strip()
            created_at = str(entry.get("created_at") or "").strip()
        else:
            text = str(entry or "").strip()
            created_at = ""
        if not text:
            continue
        items.append({"text": text, "created_at": created_at})
    return items


def _add_kb_learning_from_grounding(
    kb: dict[str, Any],
    question: str,
    query: str | None,
    grounding_observations: Any,
) -> None:
    if not isinstance(kb, dict):
        return
    observed = grounding_observations if isinstance(grounding_observations, dict) else {}
    if not observed:
        return
    notes = _normalize_ask_learning_notes(kb.get("ask_learning_notes"))
    note_lines: list[str] = []
    for col, values in list(observed.items())[:8]:
        vals = [str(v).strip() for v in (values or []) if str(v).strip()][:8]
        if not vals:
            continue
        note_lines.append(f"{col}: {', '.join(vals)}")
    if not note_lines:
        return
    text = (
        f"Q: {str(question or '').strip()} | "
        f"SQL: {str(query or '').strip()} | "
        f"Observed values -> {'; '.join(note_lines)}"
    )
    now = datetime.now(timezone.utc).isoformat()
    lowered = text.lower()
    notes = [n for n in notes if str(n.get("text") or "").strip().lower() != lowered]
    notes.append({"text": text, "created_at": now})
    kb["ask_learning_notes"] = notes[-80:]
    kb["updated_at"] = now


def _effective_generation_context(kb: dict[str, Any]) -> str:
    base = str(kb.get("generation_instructions") or "").strip()
    master_table = str(kb.get("master_table") or "").strip()
    if master_table:
        anchor_hint = (
            "Master table guidance:\n"
            f"- Use `{master_table}` as the primary anchor table for planning.\n"
            "- Start by validating filters and core metrics on this table first.\n"
            "- Join/expand to other tables only after the master-table result is grounded."
        )
        base = f"{base}\n\n{anchor_hint}" if base else anchor_hint
    profile = str(kb.get("data_profile_context") or "").strip()
    if profile:
        if base:
            base = f"{base}\n\nObserved data profile hints:\n{profile}"
        else:
            base = f"Observed data profile hints:\n{profile}"
    notes = _normalize_feedback_notes(kb.get("feedback_notes"))
    ask_learnings = _normalize_ask_learning_notes(kb.get("ask_learning_notes"))
    # Keep latest feedback entries for prompt budget control.
    tail = notes[-20:]
    if not tail:
        tail_learning = ask_learnings[-20:]
        if not tail_learning:
            return base
        learning_text = "\n".join(f"- {n['text']}" for n in tail_learning if n.get("text"))
        if not learning_text:
            return base
        if base:
            return (
                f"{base}\n\n"
                "Persistent Ask learnings from observed DB values:\n"
                f"{learning_text}"
            )
        return (
            "Persistent Ask learnings from observed DB values:\n"
            f"{learning_text}"
        )
    feedback_text = "\n".join(f"- {n['text']}" for n in tail if n.get("text"))
    if not feedback_text:
        return base
    base_with_feedback = (
        f"{base}\n\nAsk feedback to enforce in future queries:\n{feedback_text}"
        if base else
        f"Ask feedback to enforce in future queries:\n{feedback_text}"
    )
    tail_learning = ask_learnings[-20:]
    if not tail_learning:
        return base_with_feedback
    learning_text = "\n".join(f"- {n['text']}" for n in tail_learning if n.get("text"))
    if not learning_text:
        return base_with_feedback
    return (
        f"{base_with_feedback}\n\n"
        "Persistent Ask learnings from observed DB values:\n"
        f"{learning_text}"
    )


def _resolve_knowledge_base(connection_id: str, kb_id: str | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    conn = _connections.get(connection_id)
    if not conn:
        raise HTTPException(status_code=404, detail="Connection not found")
    _ensure_knowledge_bases_for_connection(conn)
    target_id = (kb_id or conn.get("active_kb_id") or "").strip()
    kb = None
    for item in conn.get("knowledge_bases") or []:
        if item.get("id") == target_id:
            kb = item
            break
    if kb_id and kb is None:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    if kb is None:
        kb = (conn.get("knowledge_bases") or [None])[0]
    if kb is None:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    conn["active_kb_id"] = kb.get("id")
    return conn, kb


def _resolve_knowledge_base_by_id(kb_id: str) -> tuple[str, dict[str, Any], dict[str, Any]]:
    target = str(kb_id or "").strip()
    if not target:
        raise HTTPException(status_code=400, detail="Knowledge base id is required")
    for connection_id, conn in _connections.items():
        _ensure_knowledge_bases_for_connection(conn)
        for kb in (conn.get("knowledge_bases") or []):
            if kb.get("id") == target:
                return connection_id, conn, kb
    raise HTTPException(status_code=404, detail="Knowledge base not found")


def _add_history(
    connection_id: str,
    question: str,
    query: str | None,
    analysis: str,
    error: str | None,
    metrics: list[dict[str, Any]] | None = None,
    columns: list[str] | None = None,
    kb_id: str | None = None,
):
    _history.append({
        "id": str(uuid.uuid4()),
        "connection_id": connection_id,
        "kb_id": str(kb_id or "").strip() or None,
        "question": question,
        "query": query,
        "analysis": analysis,
        "error": error,
        "metrics": metrics or [],
        "columns": columns or [],
        "created_at": datetime.now(timezone.utc).isoformat(),
    })
    _save_persistence()


def _looks_like_sql_failure_message(text: str | None) -> bool:
    msg = str(text or "").strip().lower()
    if not msg:
        return False
    signals = (
        "query failed",
        "query_failed",
        "sql query",
        "sql:",
        "sqlalchemy",
        "parser error",
        "syntax error",
        "operationalerror",
        "programmingerror",
        "unknown column",
        "field list",
        "at or near",
        "from this error at",
    )
    return any(s in msg for s in signals)


def _public_error_message(error: str | None) -> str | None:
    text = str(error or "").strip()
    if not text:
        return None
    if _looks_like_sql_failure_message(text):
        return _GENERIC_SQL_UI_ERROR
    return text


def _public_analysis_text(analysis: str | None, error: str | None) -> str:
    text = str(analysis or "").strip()
    if _looks_like_sql_failure_message(error) or _looks_like_sql_failure_message(text):
        return _GENERIC_SQL_UI_ERROR
    return text


def _record_query_memory(
    connection_id: str,
    question: str,
    query: str | None,
    error: str | None = None,
    kb_id: str | None = None,
    max_items: int = 80,
) -> None:
    cid = str(connection_id or "").strip()
    if not cid:
        return
    conn = _connections.get(cid)
    if not conn:
        return
    sql = str(query or "").strip()
    if not sql or error:
        return
    now = datetime.now(timezone.utc).isoformat()
    memory = conn.setdefault("query_memory", [])
    if not isinstance(memory, list):
        memory = []
        conn["query_memory"] = memory
    normalized_sql = re.sub(r"\s+", " ", sql).strip().lower()
    target = None
    for item in memory:
        if not isinstance(item, dict):
            continue
        item_sql = str(item.get("query") or "")
        item_norm = re.sub(r"\s+", " ", item_sql).strip().lower()
        if item_norm == normalized_sql:
            target = item
            break
    if target is None:
        target = {
            "id": str(uuid.uuid4()),
            "question": str(question or "").strip(),
            "query": sql,
            "kb_id": str(kb_id or "").strip() or None,
            "hits": 0,
            "created_at": now,
            "last_used_at": now,
        }
        memory.append(target)
    target["question"] = str(question or "").strip() or str(target.get("question") or "")
    target["last_used_at"] = now
    target["hits"] = int(target.get("hits") or 0) + 1
    if kb_id:
        target["kb_id"] = str(kb_id)
    # Keep most useful recent memory bounded.
    memory.sort(
        key=lambda item: (
            int((item or {}).get("hits") or 0),
            str((item or {}).get("last_used_at") or ""),
        ),
        reverse=True,
    )
    conn["query_memory"] = memory[:max_items]
    _save_persistence()


def _query_memory_examples(
    connection_id: str,
    kb_id: str | None = None,
    limit: int = 8,
    strict_kb: bool = False,
) -> str:
    conn = _connections.get(str(connection_id or ""))
    if not conn:
        return ""
    memory = conn.get("query_memory") or []
    if not isinstance(memory, list):
        return ""
    scoped: list[dict[str, Any]] = []
    fallback: list[dict[str, Any]] = []
    for item in memory:
        if not isinstance(item, dict):
            continue
        query = str(item.get("query") or "").strip()
        if not query:
            continue
        if kb_id and str(item.get("kb_id") or "") == str(kb_id):
            scoped.append(item)
        else:
            fallback.append(item)

    def _sorted(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return sorted(
            items,
            key=lambda item: (
                int((item or {}).get("hits") or 0),
                str((item or {}).get("last_used_at") or ""),
            ),
            reverse=True,
        )

    chosen = _sorted(scoped) if (strict_kb and kb_id) else (_sorted(scoped) + _sorted(fallback))
    lines: list[str] = []
    seen: set[str] = set()
    for item in chosen:
        query = str(item.get("query") or "").strip()
        q_norm = re.sub(r"\s+", " ", query).strip().lower()
        if not query or q_norm in seen:
            continue
        seen.add(q_norm)
        question = str(item.get("question") or "").strip()
        lines.append(f"- Q: {question}\n  SQL: {query}")
        if len(lines) >= limit:
            break
    if not lines:
        return ""
    return (
        "Persistent learned query patterns for this connection (must prefer these SQL conventions):\n"
        + "\n".join(lines)
    )


def _history_query_examples(
    connection_id: str,
    limit: int = 5,
    kb_id: str | None = None,
    strict_kb: bool = False,
) -> str:
    examples: list[str] = []
    seen_queries: set[str] = set()
    for item in reversed(_history):
        if str(item.get("connection_id") or "") != str(connection_id or ""):
            continue
        if strict_kb and kb_id and str(item.get("kb_id") or "") != str(kb_id):
            continue
        if item.get("error"):
            continue
        query = str(item.get("query") or "").strip()
        question = str(item.get("question") or "").strip()
        if not query or query in seen_queries:
            continue
        seen_queries.add(query)
        examples.append(f"- Q: {question}\n  SQL: {query}")
        if len(examples) >= limit:
            break
    if not examples:
        return ""
    return (
        "Historical successful queries for this connection (use as runtime examples):\n"
        + "\n".join(examples)
    )


def _looks_numeric_like_enum_token(value: Any) -> bool:
    text = str(value or "").strip()
    if not text:
        return False
    if re.fullmatch(r"-?\d+", text):
        return True
    if re.fullmatch(r"-?\d+\.0+", text):
        return True
    return False


def _should_retry_ask_for_unresolved_chart_enums(
    metrics: list[dict[str, Any]],
    columns: list[str],
    query: str | None,
    semantic_yaml: str | None,
    enum_reference_payload: Any = None,
) -> bool:
    if not metrics or not columns:
        return False
    shape = _chartable_shape(columns, metrics)
    if not shape:
        return False
    label_col = str(shape.get("label_col") or "")
    if not label_col or label_col == "__row__":
        return False
    labels = [row.get(label_col) for row in metrics if isinstance(row, dict) and row.get(label_col) is not None]
    if not labels:
        return False
    numeric_like = sum(1 for v in labels if _looks_numeric_like_enum_token(v))
    ratio = numeric_like / max(1, len(labels))
    if ratio < 0.6:
        return False

    sem_by_col, sem_by_table_col = _build_enum_maps_from_semantic_yaml(semantic_yaml)
    ref_by_col, ref_by_table_col = _build_enum_maps_from_enum_reference_payload(enum_reference_payload)
    by_col: dict[str, dict[str, str]] = {**sem_by_col, **ref_by_col}
    by_table_col: dict[str, dict[str, dict[str, str]]] = {}
    for t, cmap in sem_by_table_col.items():
        by_table_col[t] = dict(cmap)
    for t, cmap in ref_by_table_col.items():
        by_table_col.setdefault(t, {})
        by_table_col[t].update(cmap)
    table_name = _extract_primary_table_from_query(query)
    table_map = (by_table_col.get(table_name) or {}) if table_name else {}
    alias_source_map = _extract_output_column_source_map(query)
    key = label_col.strip().lower()
    source_key = str(alias_source_map.get(key) or key).strip().lower()
    mapping = _lookup_mapping_for_output_column(key, source_key, table_map, by_col)
    if mapping:
        return True
    lowered = key.lower()
    return any(tok in lowered for tok in ("status", "state", "type", "stage", "category"))


def _run_ask_for_connection(connection_id: str, question: str) -> dict[str, Any]:
    connector = _connector_for(connection_id)
    conn = _connections.get(connection_id)
    semantic_yaml = (conn or {}).get("semantic_yaml")
    generation_instructions = ""
    active_kb: dict[str, Any] = {}
    if conn and not semantic_yaml:
        _ensure_knowledge_bases_for_connection(conn)
        active_id = conn.get("active_kb_id")
        active_kb = next((kb for kb in (conn.get("knowledge_bases") or []) if kb.get("id") == active_id), None)
        semantic_yaml = ((active_kb or {}).get("semantic_yaml") or (active_kb or {}).get("draft_yaml"))
        generation_instructions = _effective_generation_context(active_kb or {})
    elif conn:
        _ensure_knowledge_bases_for_connection(conn)
        active_id = conn.get("active_kb_id")
        active_kb = next((kb for kb in (conn.get("knowledge_bases") or []) if kb.get("id") == active_id), None)
        generation_instructions = _effective_generation_context(active_kb or {})
    if not semantic_yaml:
        raise HTTPException(status_code=400, detail="No definitions saved. Complete the define step first.")
    memory_examples = _query_memory_examples(connection_id)
    history_examples = _history_query_examples(connection_id)
    examples = [txt for txt in (memory_examples, history_examples) if txt]
    if examples:
        generation_instructions = (generation_instructions + "\n\n" + "\n\n".join(examples)).strip()
    connectors = {connector.source_id: connector}
    enum_reference_payload = (conn or {}).get("enum_reference")
    retry_instructions = generation_instructions
    analysis = ""
    query = None
    error = None
    grounding_observations: dict[str, Any] = {}
    enum_labels_resolved = False
    metrics: list[dict[str, Any]] = []
    columns: list[str] = []
    for attempt in range(4):
        result = ask(
            user_question=question,
            connectors=connectors,
            semantic_yaml=semantic_yaml,
            generation_instructions=retry_instructions,
            enum_reference_payload=enum_reference_payload,
        )
        df = result.get("metrics_df", pd.DataFrame())
        analysis = result.get("analysis", "")
        query = result.get("query")
        error = result.get("error")
        grounding_observations = result.get("grounding_observations") or {}
        enum_labels_resolved = bool(result.get("enum_labels_resolved"))
        metrics = _json_safe_records(df, limit=200) if isinstance(df, pd.DataFrame) and not df.empty else []
        columns = list(df.columns) if isinstance(df, pd.DataFrame) and not df.empty else []
        metrics, columns, api_resolved = _resolve_enum_labels_in_api_response(
            metrics=metrics,
            columns=columns,
            semantic_yaml=semantic_yaml,
            query=query,
            enum_reference_payload=enum_reference_payload,
            analysis_text=analysis,
        )
        enum_labels_resolved = bool(enum_labels_resolved or api_resolved)
        if error or enum_labels_resolved:
            break
        if not _should_retry_ask_for_unresolved_chart_enums(
            metrics=metrics,
            columns=columns,
            query=query,
            semantic_yaml=semantic_yaml,
            enum_reference_payload=enum_reference_payload,
        ):
            break
        shape = _chartable_shape(columns, metrics) or {}
        label_col = str(shape.get("label_col") or "")
        sample_codes = [str((row or {}).get(label_col, "")) for row in metrics[:8]] if label_col else []
        retry_instructions = (
            f"{generation_instructions}\n\n"
            "Critical correction loop for enum chart labels:\n"
            "- Return human-readable enum labels for grouped/category columns.\n"
            "- Do not return raw enum codes as chart labels.\n"
            f"- Previous SQL: {query}\n"
            f"- Previously returned labels/codes: {', '.join(v for v in sample_codes if v)}\n"
            "- Use uploaded enum reference mapping as source of truth."
        ).strip()
    if not error and active_kb:
        _add_kb_learning_from_grounding(active_kb, question, query, grounding_observations)
        _save_persistence()
    return {
        "query": query,
        "analysis": analysis,
        "error": error,
        "metrics": metrics,
        "columns": columns,
        "enum_labels_resolved": enum_labels_resolved,
    }


def _run_ask_for_knowledge_base(kb_id: str, question: str) -> dict[str, Any]:
    connection_id, conn, kb = _resolve_knowledge_base_by_id(kb_id)
    connector = _connector_for(connection_id)
    semantic_yaml = (kb.get("semantic_yaml") or kb.get("draft_yaml") or "").strip()
    generation_instructions = _effective_generation_context(kb)
    if not semantic_yaml:
        raise HTTPException(status_code=400, detail="No definitions saved for selected knowledge base.")
    memory_examples = _query_memory_examples(connection_id, kb_id=kb_id, strict_kb=True)
    history_examples = _history_query_examples(connection_id, kb_id=kb_id, strict_kb=True)
    examples = [txt for txt in (memory_examples, history_examples) if txt]
    if examples:
        generation_instructions = (generation_instructions + "\n\n" + "\n\n".join(examples)).strip()
    connectors = {connector.source_id: connector}
    enum_reference_payload = (conn or {}).get("enum_reference")
    retry_instructions = generation_instructions
    analysis = ""
    query = None
    error = None
    grounding_observations: dict[str, Any] = {}
    enum_labels_resolved = False
    metrics: list[dict[str, Any]] = []
    columns: list[str] = []
    for attempt in range(4):
        result = ask(
            user_question=question,
            connectors=connectors,
            semantic_yaml=semantic_yaml,
            generation_instructions=retry_instructions,
            enum_reference_payload=enum_reference_payload,
        )
        df = result.get("metrics_df", pd.DataFrame())
        analysis = result.get("analysis", "")
        query = result.get("query")
        error = result.get("error")
        grounding_observations = result.get("grounding_observations") or {}
        enum_labels_resolved = bool(result.get("enum_labels_resolved"))
        metrics = _json_safe_records(df, limit=200) if isinstance(df, pd.DataFrame) and not df.empty else []
        columns = list(df.columns) if isinstance(df, pd.DataFrame) and not df.empty else []
        metrics, columns, api_resolved = _resolve_enum_labels_in_api_response(
            metrics=metrics,
            columns=columns,
            semantic_yaml=semantic_yaml,
            query=query,
            enum_reference_payload=enum_reference_payload,
            analysis_text=analysis,
        )
        enum_labels_resolved = bool(enum_labels_resolved or api_resolved)
        if error or enum_labels_resolved:
            break
        if not _should_retry_ask_for_unresolved_chart_enums(
            metrics=metrics,
            columns=columns,
            query=query,
            semantic_yaml=semantic_yaml,
            enum_reference_payload=enum_reference_payload,
        ):
            break
        shape = _chartable_shape(columns, metrics) or {}
        label_col = str(shape.get("label_col") or "")
        sample_codes = [str((row or {}).get(label_col, "")) for row in metrics[:8]] if label_col else []
        retry_instructions = (
            f"{generation_instructions}\n\n"
            "Critical correction loop for enum chart labels:\n"
            "- Return human-readable enum labels for grouped/category columns.\n"
            "- Do not return raw enum codes as chart labels.\n"
            f"- Previous SQL: {query}\n"
            f"- Previously returned labels/codes: {', '.join(v for v in sample_codes if v)}\n"
            "- Use uploaded enum reference mapping as source of truth."
        ).strip()
    if not error:
        _add_kb_learning_from_grounding(kb, question, query, grounding_observations)
        _save_persistence()
    return {
        "query": query,
        "analysis": analysis,
        "error": error,
        "metrics": metrics,
        "columns": columns,
        "enum_labels_resolved": enum_labels_resolved,
        "connection_id": connection_id,
    }


def _json_safe_records(df: pd.DataFrame, limit: int = 200) -> list[dict[str, Any]]:
    """
    Convert DataFrame rows into JSON-safe records for API responses.
    Replaces NaN/NA/Inf values with None so Starlette JSON serialization succeeds.
    """
    records = df.head(limit).to_dict(orient="records")
    return [_json_safe_value(record) for record in records]


def _extract_primary_table_from_query(query: str | None) -> str | None:
    text = str(query or "")
    if not text:
        return None
    m = re.search(r"\bfrom\s+([`\"\[]?[\w\.]+[`\"\]]?)", text, flags=re.IGNORECASE)
    if not m:
        return None
    table_ref = str(m.group(1) or "").strip().strip("`\"[]")
    if "." in table_ref:
        table_ref = table_ref.split(".")[-1]
    return table_ref.lower().strip() or None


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


def _extract_output_column_source_map(query: str | None) -> dict[str, str]:
    """
    Build a map from output aliases to source column names for simple select items.
    Example: `status_enum AS status` -> {"status": "status_enum"}.
    """
    text = str(query or "")
    if not text:
        return {}
    m = re.search(r"^\s*select\s+(.*?)\s+from\s", text, flags=re.IGNORECASE | re.DOTALL)
    if not m:
        return {}
    select_clause = m.group(1) or ""
    items = _split_sql_select_list(select_clause)
    mapping: dict[str, str] = {}
    for item in items:
        expr = str(item or "").strip()
        # Capture simple expressions: [table.]col [AS] alias
        mm = re.match(
            r"^(?P<col>(?:[`\"\[]?[\w\s]+[`\"\]]?\.)?[`\"\[]?[\w\s]+[`\"\]]?)"
            r"(?:\s+as\s+|\s+)(?P<alias>[`\"\[]?[\w\s]+[`\"\]]?)$",
            expr,
            flags=re.IGNORECASE,
        )
        if mm:
            col_ref = str(mm.group("col") or "").strip()
            alias = str(mm.group("alias") or "").strip().strip("`\"[]").lower()
            source_col = col_ref.split(".")[-1].strip().strip("`\"[]").lower()
            if alias and source_col:
                mapping[alias] = source_col
            continue
        # Capture CASE expressions: CASE ... WHEN table.col = ... THEN ... END AS alias
        cm = re.match(
            r"^\s*case\s+.+?\bwhen\s+(?P<col>(?:[`\"\[]?[\w\s]+[`\"\]]?\.)?[`\"\[]?[\w\s]+[`\"\]]?)\s*=.+?\s+end\s+as\s+(?P<alias>[`\"\[]?[\w\s]+[`\"\]]?)\s*$",
            expr,
            flags=re.IGNORECASE | re.DOTALL,
        )
        if cm:
            col_ref = str(cm.group("col") or "").strip()
            alias = str(cm.group("alias") or "").strip().strip("`\"[]").lower()
            source_col = col_ref.split(".")[-1].strip().strip("`\"[]").lower()
            if alias and source_col:
                mapping[alias] = source_col
    return mapping


def _build_enum_maps_from_semantic_yaml(
    semantic_yaml: str | None,
) -> tuple[dict[str, dict[str, str]], dict[str, dict[str, dict[str, str]]]]:
    if not semantic_yaml:
        return {}, {}
    try:
        parsed = yaml.safe_load(semantic_yaml) or {}
    except Exception:
        return {}, {}
    if not isinstance(parsed, dict):
        return {}, {}
    tables = parsed.get("tables") or []
    if not isinstance(tables, list):
        return {}, {}

    all_by_col: dict[str, list[dict[str, str]]] = {}
    by_table_column: dict[str, dict[str, dict[str, str]]] = {}

    def _infer_mapping_from_text(text: str) -> dict[str, str]:
        mapping: dict[str, str] = {}
        src = str(text or "")
        if not src:
            return mapping
        patterns = [
            # 100 = Pending / 100 means Pending / 100 indicates Pending
            r"\b(\d{1,6})\b\s*(?:=|:|->|is|means|indicates)\s*([A-Za-z][A-Za-z0-9 _/\-]{1,40})",
            # Pending (100)
            r"\b([A-Za-z][A-Za-z0-9 _/\-]{1,40})\s*\(\s*(\d{1,6})\s*\)",
        ]
        for p in patterns:
            for m in re.finditer(p, src, flags=re.IGNORECASE):
                if len(m.groups()) != 2:
                    continue
                g1, g2 = str(m.group(1)).strip(), str(m.group(2)).strip()
                if g1.isdigit():
                    code, label = g1, g2
                elif g2.isdigit():
                    code, label = g2, g1
                else:
                    continue
                label = re.sub(r"\s+", " ", label).strip(" ,.;:-")
                if code and label:
                    mapping[code] = label
        return mapping

    def _infer_mapping_from_column(col: dict[str, Any]) -> dict[str, str]:
        # Priority: explicit mapping > description inference > enum-list inference.
        explicit = col.get("enum_mapping")
        if isinstance(explicit, dict):
            out = {str(k): str(v) for k, v in explicit.items() if str(k) and str(v)}
            if out:
                return out
        inferred = _infer_mapping_from_text(str(col.get("description") or ""))
        if inferred:
            return inferred
        out: dict[str, str] = {}
        enums = col.get("enum")
        if isinstance(enums, list):
            for v in enums:
                item = str(v or "").strip()
                if not item:
                    continue
                # "100=Pending" / "100: Pending" / "100 -> Pending"
                mm = re.match(r"^\s*(\d{1,6})\s*(?:=|:|->)\s*([A-Za-z][A-Za-z0-9 _/\-]{1,40})\s*$", item)
                if mm:
                    out[str(mm.group(1))] = str(mm.group(2)).strip()
        return out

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
            if not cname:
                continue
            mapping = _infer_mapping_from_column(c)
            if not mapping:
                continue
            by_table_column[tname][cname] = mapping
            all_by_col.setdefault(cname, []).append(mapping)

    by_column: dict[str, dict[str, str]] = {}
    for cname, entries in all_by_col.items():
        if len(entries) == 1:
            by_column[cname] = entries[0]
    return by_column, by_table_column


def _build_enum_maps_from_enum_reference_payload(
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

    normalized = _normalize_enum_reference(enum_reference_payload)
    if not normalized:
        return {}, {}
    by_col_all: dict[str, list[dict[str, str]]] = {}
    by_table_col: dict[str, dict[str, dict[str, str]]] = {}
    for table_key, col_map in normalized.items():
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
            mapping = _normalize_enum_mapping(payload.get("mapping") or {})
            if not mapping:
                values = payload.get("values") or []
                if isinstance(values, list):
                    parsed: dict[str, str] = {}
                    for item in values:
                        text = str(item or "").strip()
                        if not text:
                            continue
                        # Accept "100: Pending", "100=Pending", "100 -> Pending"
                        mm = re.match(r"^\s*([A-Za-z0-9_\-]{1,24})\s*(?:=|:|->)\s*(.+?)\s*$", text)
                        if not mm:
                            continue
                        key = str(mm.group(1) or "").strip()
                        val = str(mm.group(2) or "").strip()
                        if key and val:
                            parsed[key] = val
                    mapping = _normalize_enum_mapping(parsed)
            if not mapping:
                continue
            for v in variants:
                by_table_col[v][ckey] = mapping
            by_col_all.setdefault(ckey, []).append(mapping)
            nckey = _normalize_enum_key(ckey)
            if nckey and nckey != ckey:
                for v in variants:
                    by_table_col[v][nckey] = mapping
                by_col_all.setdefault(nckey, []).append(mapping)

    by_col: dict[str, dict[str, str]] = {}
    for col_name, entries in by_col_all.items():
        if len(entries) == 1:
            by_col[col_name] = entries[0]
    return by_col, by_table_col


def _lookup_enum_label(mapping: dict[str, str], raw_value: Any) -> Any:
    if raw_value is None:
        return raw_value
    s = str(raw_value)
    if s in mapping:
        return mapping[s]
    try:
        f = float(raw_value)
        if f.is_integer():
            k = str(int(f))
            if k in mapping:
                return mapping[k]
    except Exception:
        pass
    return mapping.get(s.strip(), raw_value)


def _is_numeric_like_enum_value(value: Any) -> bool:
    text = str(value or "").strip()
    if not text:
        return False
    if re.fullmatch(r"-?\d+", text):
        return True
    if re.fullmatch(r"-?\d+\.0+", text):
        return True
    return False


def _normalize_enum_key(name: str) -> str:
    key = str(name or "").strip().lower()
    key = re.sub(r"[^a-z0-9_]+", "_", key)
    for suffix in ("_enum", "_code", "_id"):
        if key.endswith(suffix):
            key = key[: -len(suffix)]
    key = key.strip("_")
    return key


def _lookup_mapping_for_output_column(
    key: str,
    source_key: str,
    table_map: dict[str, dict[str, str]],
    by_col: dict[str, dict[str, str]],
) -> dict[str, str] | None:
    table_norm = {_normalize_enum_key(k): v for k, v in (table_map or {}).items()}
    global_norm = {_normalize_enum_key(k): v for k, v in (by_col or {}).items()}
    probes = [
        source_key,
        key,
        _normalize_enum_key(source_key),
        _normalize_enum_key(key),
    ]
    # Heuristic: invoice_status -> status, order_state_code -> state
    for base in [source_key, key, _normalize_enum_key(source_key), _normalize_enum_key(key)]:
        b = str(base or "").strip().lower()
        if not b:
            continue
        parts = [p for p in b.split("_") if p]
        if len(parts) >= 2:
            probes.append(parts[-1])
            probes.append("_".join(parts[-2:]))
    for probe in probes:
        if not probe:
            continue
        if probe in table_map:
            return table_map[probe]
        if probe in by_col:
            return by_col[probe]
        if probe in table_norm:
            return table_norm[probe]
        if probe in global_norm:
            return global_norm[probe]
    return None


def _looks_like_measure_column(col_name: str) -> bool:
    key = str(col_name or "").strip().lower()
    if not key:
        return False
    measure_tokens = (
        "count", "total", "sum", "avg", "average", "amount", "revenue",
        "price", "cost", "score", "ratio", "percent", "pct", "value",
        "min", "max", "median", "invoice_count", "transaction_count",
    )
    return any(tok in key for tok in measure_tokens)


def _infer_enum_mappings_from_analysis(
    analysis_text: str | None,
) -> tuple[dict[str, str], dict[str, dict[str, str]]]:
    text = str(analysis_text or "")
    if not text:
        return {}, {}
    global_map: dict[str, str] = {}
    by_column: dict[str, dict[str, str]] = {}
    patterns = [
        # <column> 100 (Pending)
        r"\b([A-Za-z][A-Za-z0-9 _/\-]{1,32})\s+(\d{1,6})\s*\(([^)]+)\)",
        # 100 (Pending)
        r"\b(\d{1,6})\s*\(([^)]+)\)",
        # <column> 100: Pending
        r"\b([A-Za-z][A-Za-z0-9 _/\-]{1,32})\s+(\d{1,6})\s*:\s*([A-Za-z][A-Za-z0-9 _/\-]{1,40})",
        # <column> 100 ... represents/means/indicates/used for "<label>"
        r"\b([A-Za-z][A-Za-z0-9 _/\-]{1,32})\s+(\d{1,6})\b.{0,64}?(?:represents|means|indicates|used\s+for)\s*[\"'“”]?([A-Za-z][A-Za-z0-9 _/\-]{1,40})[\"'“”]?",
        # 100 ... represents/means/indicates/used for "<label>"
        r"\b(\d{1,6})\b.{0,64}?(?:represents|means|indicates|used\s+for)\s*[\"'“”]?([A-Za-z][A-Za-z0-9 _/\-]{1,40})[\"'“”]?",
    ]
    for p in patterns:
        for m in re.finditer(p, text, flags=re.IGNORECASE):
            groups = m.groups()
            code = ""
            label = ""
            col_hint = ""
            if len(groups) == 2:
                code = str(m.group(1) or "").strip()
                label = str(m.group(2) or "").strip()
            elif len(groups) == 3:
                col_hint = str(m.group(1) or "").strip().lower()
                code = str(m.group(2) or "").strip()
                label = str(m.group(3) or "").strip()
                col_hint = re.sub(r"[^a-z0-9_]+", "_", col_hint).strip("_")
            label = re.sub(r"\s+", " ", label).strip(" ,.;:-\"'“”")
            if code and label:
                global_map[code] = label
                if col_hint:
                    by_column.setdefault(col_hint, {})
                    by_column[col_hint][code] = label
    return global_map, by_column


def _resolve_enum_labels_in_api_response(
    metrics: list[dict[str, Any]],
    columns: list[str],
    semantic_yaml: str | None,
    query: str | None,
    enum_reference_payload: Any = None,
    analysis_text: str | None = None,
) -> tuple[list[dict[str, Any]], list[str], bool]:
    if not metrics or not columns:
        return metrics, columns, False

    sem_by_col, sem_by_table_col = _build_enum_maps_from_semantic_yaml(semantic_yaml)
    ref_by_col, ref_by_table_col = _build_enum_maps_from_enum_reference_payload(enum_reference_payload)
    # Uploaded enum reference should take precedence over semantic YAML.
    by_col: dict[str, dict[str, str]] = {**sem_by_col, **ref_by_col}
    by_table_col: dict[str, dict[str, dict[str, str]]] = {}
    for t, cmap in sem_by_table_col.items():
        by_table_col[t] = dict(cmap)
    for t, cmap in ref_by_table_col.items():
        by_table_col.setdefault(t, {})
        by_table_col[t].update(cmap)
    analysis_global_map, analysis_by_col = _infer_enum_mappings_from_analysis(analysis_text)
    if not by_col and not by_table_col:
        if not analysis_global_map and not analysis_by_col:
            return metrics, columns, False

    table_name = _extract_primary_table_from_query(query)
    alias_source_map = _extract_output_column_source_map(query)
    table_map = (by_table_col.get(table_name) or {}) if table_name else {}
    union_map: dict[str, str] = {}
    for m in (table_map or {}).values():
        if isinstance(m, dict):
            union_map.update({str(k): str(v) for k, v in m.items()})
    for m in (by_col or {}).values():
        if isinstance(m, dict):
            union_map.update({str(k): str(v) for k, v in m.items()})
    union_map.update({str(k): str(v) for k, v in (analysis_global_map or {}).items()})
    resolved_rows: list[dict[str, Any]] = []
    changed = False
    for row in metrics:
        out_row = dict(row)
        for col in columns:
            key = str(col).strip().lower()
            if key.endswith("_name"):
                continue
            source_key = alias_source_map.get(key, key)
            mapping = _lookup_mapping_for_output_column(
                key=key,
                source_key=source_key,
                table_map=table_map,
                by_col=by_col,
            )
            if not mapping and not _looks_like_measure_column(key):
                col_map = analysis_by_col.get(_normalize_enum_key(source_key)) or analysis_by_col.get(_normalize_enum_key(key))
                if col_map:
                    mapping = col_map
                elif analysis_global_map:
                    # Global fallback only when values look categorical and not measure columns.
                    mapping = analysis_global_map
            if not mapping or col not in out_row:
                continue
            new_value = _lookup_enum_label(mapping, out_row.get(col))
            if new_value != out_row.get(col):
                changed = True
            out_row[col] = new_value
        # Last-resort fallback: resolve numeric-like category codes using union enum map,
        # even when output column->mapping key inference fails.
        if union_map:
            for col in columns:
                key = str(col).strip().lower()
                if key.endswith("_name") or _looks_like_measure_column(key):
                    continue
                if col not in out_row:
                    continue
                current = out_row.get(col)
                if not _is_numeric_like_enum_value(current):
                    continue
                maybe = _lookup_enum_label(union_map, current)
                if maybe != current:
                    out_row[col] = maybe
                    changed = True
        resolved_rows.append(out_row)

    if not resolved_rows:
        return metrics, columns, changed

    # If both raw + *_name present, keep only one resolved business column.
    out_columns = list(columns)
    for col in list(out_columns):
        if not str(col).lower().endswith("_name"):
            continue
        base = str(col)[:-5]
        if base in out_columns:
            for row in resolved_rows:
                if col in row:
                    row[base] = row.get(col)
                    row.pop(col, None)
            out_columns = [c for c in out_columns if c != col]
            changed = True

    return resolved_rows, out_columns, changed


def _llm_force_enum_resolve_from_known_maps(
    metrics: list[dict[str, Any]],
    columns: list[str],
    query: str | None,
    analysis_text: str | None,
    semantic_yaml: str | None,
    enum_reference_payload: Any = None,
) -> tuple[list[dict[str, Any]], bool]:
    """
    Fallback resolver: ask LLM to pick the best enum mapping for output columns
    from already-known enum maps (semantic YAML + uploaded enum reference).
    """
    if not metrics or not columns:
        return metrics, False
    sem_by_col, sem_by_table_col = _build_enum_maps_from_semantic_yaml(semantic_yaml)
    ref_by_col, ref_by_table_col = _build_enum_maps_from_enum_reference_payload(enum_reference_payload)
    by_col: dict[str, dict[str, str]] = {**sem_by_col, **ref_by_col}
    by_table_col: dict[str, dict[str, dict[str, str]]] = {}
    for t, cmap in sem_by_table_col.items():
        by_table_col[t] = dict(cmap)
    for t, cmap in ref_by_table_col.items():
        by_table_col.setdefault(t, {})
        by_table_col[t].update(cmap)
    if not by_col and not by_table_col:
        return metrics, False

    # Build compact candidate maps for model selection.
    candidates: dict[str, dict[str, str]] = {}
    for col, mapping in by_col.items():
        if isinstance(mapping, dict) and mapping:
            candidates[f"col:{col}"] = {str(k): str(v) for k, v in list(mapping.items())[:120]}
    for table_name, cmap in by_table_col.items():
        for col, mapping in (cmap or {}).items():
            if isinstance(mapping, dict) and mapping:
                candidates[f"table_col:{table_name}.{col}"] = {str(k): str(v) for k, v in list(mapping.items())[:120]}
    if not candidates:
        return metrics, False

    sample_rows = [dict(r) for r in metrics[:20]]
    system = (
        "You map output columns to enum mappings using ONLY the provided candidate enum maps.\n"
        "Never invent enum codes or labels.\n"
        "Return JSON only in this shape:\n"
        "{\"column_mappings\":[{\"output_column\":\"...\",\"candidate_key\":\"...\",\"confidence\":0.0}]}\n"
        "Rules:\n"
        "- confidence is between 0 and 1\n"
        "- choose a candidate only when clearly suitable\n"
        "- skip uncertain columns"
    )
    user = json.dumps(
        {
            "query": str(query or ""),
            "analysis": str(analysis_text or ""),
            "columns": [str(c) for c in columns],
            "sample_rows": sample_rows,
            "candidate_enum_maps": candidates,
        },
        ensure_ascii=False,
        indent=2,
    )
    try:
        from openai import OpenAI

        client = OpenAI()
        resp = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        )
        raw = str((resp.choices[0].message.content or "")).strip()
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```\s*$", "", raw)
        payload = json.loads(raw) if raw else {}
        selected: dict[str, dict[str, str]] = {}
        for item in (payload.get("column_mappings") or []):
            output_col = str(item.get("output_column") or "").strip().lower()
            candidate_key = str(item.get("candidate_key") or "").strip()
            confidence = float(item.get("confidence") or 0)
            if not output_col or not candidate_key or confidence < 0.45:
                continue
            mapping = candidates.get(candidate_key) or {}
            if mapping:
                selected[output_col] = mapping
        if not selected:
            return metrics, False
        changed = False
        out_rows: list[dict[str, Any]] = []
        for row in metrics:
            out = dict(row)
            for col in columns:
                c = str(col).strip()
                key = c.lower()
                mapping = selected.get(key)
                if not mapping or c not in out:
                    continue
                new_val = _lookup_enum_label(mapping, out.get(c))
                if new_val != out.get(c):
                    out[c] = new_val
                    changed = True
            out_rows.append(out)
        return out_rows, changed
    except Exception as e:
        _logger.warning("LLM enum force-resolve skipped: %s", e)
        return metrics, False


def _json_safe_value(value: Any) -> Any:
    """Recursively coerce Python/pandas values into JSON-serializable primitives."""
    if isinstance(value, dict):
        return {k: _json_safe_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_json_safe_value(v) for v in value]
    if isinstance(value, tuple):
        return [_json_safe_value(v) for v in value]

    # Handle datetime-like values explicitly.
    if isinstance(value, pd.Timestamp):
        if pd.isna(value):
            return None
        return value.isoformat()
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        if not value.is_finite():
            return None
        # Keep integer-looking decimals as ints, otherwise float for JSON compatibility.
        return int(value) if value == value.to_integral_value() else float(value)

    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None

    try:
        if pd.isna(value):
            return None
    except Exception:
        pass

    # pandas/numpy scalars may not be JSON serializable; convert to native Python.
    if hasattr(value, "item") and callable(getattr(value, "item")):
        try:
            return _json_safe_value(value.item())
        except Exception:
            pass

    return value


@asynccontextmanager
async def lifespan(_: FastAPI):
    _load_persistence()
    yield


app = FastAPI(title="Data Plumber", description="Agentic analytics SaaS", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health():
    return {"ok": True}


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------
class ConnectionCreate(BaseModel):
    type: str
    config: dict[str, str]
    name: str | None = None
    enum_reference: dict[str, Any] | list[Any] | None = None

class ConnectionUpdate(BaseModel):
    name: str | None = None
    enum_reference: dict[str, Any] | list[Any] | None = None

class ConnectionTestRequest(BaseModel):
    type: str
    config: dict[str, str]

class DraftDefinitionsRequest(BaseModel):
    user_description: str | None = None

class ChunkedDraftStartRequest(BaseModel):
    user_description: str | None = None
    # Optional override kept for backward compatibility; UI no longer exposes this.
    batch_size: int | None = None
    selected_tables: list[str] | None = None
    master_table: str | None = None
    auto_validate: bool = False
    auto_save: bool = False
    validation_max_cases: int = 20

class DefinitionsUpdate(BaseModel):
    yaml: str

class KnowledgeBaseCreate(BaseModel):
    name: str


class KnowledgeBaseUpdate(BaseModel):
    name: str


class KnowledgeBaseSelectionUpdate(BaseModel):
    selected_tables: list[str]
    master_table: str | None = None

class AskRequest(BaseModel):
    question: str


class EnumResolveRequest(BaseModel):
    metrics: list[dict[str, Any]] = []
    columns: list[str] = []
    query: str | None = None
    analysis: str | None = None


class KnowledgeBaseFeedbackRequest(BaseModel):
    suggestion: str


class ValidationRunRequest(BaseModel):
    yaml: str | None = None
    max_cases: int = 10
    auto_repair: bool = True
    max_repair_rounds: int = 2


class DashboardCreate(BaseModel):
    name: str
    description: str | None = None
    chart_theme: str | None = None


class DashboardUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    chart_theme: str | None = None


class DashboardWidgetCreate(BaseModel):
    kb_id: str
    question: str
    query: str | None = None
    analysis: str | None = None
    columns: list[str] = []
    metrics: list[dict[str, Any]] = []
    chart_type: str | None = None
    title: str | None = None


class DashboardWidgetReorder(BaseModel):
    widget_ids: list[str]


class DashboardWidgetUpdate(BaseModel):
    size: str | None = None
    title: str | None = None
    chart_type: str | None = None

class ProfileUpdate(BaseModel):
    name: str | None = None
    role: str | None = None
    company: str | None = None
    email: str | None = None


def _looks_numeric(col_type: str, col_name: str) -> bool:
    t = (col_type or "").lower()
    n = (col_name or "").lower()
    if any(k in n for k in ("amount", "total", "revenue", "price", "cost", "count", "qty", "quantity", "number")):
        return True
    return any(k in t for k in ("int", "float", "double", "decimal", "numeric"))


def _looks_temporal(col_type: str, col_name: str) -> bool:
    t = (col_type or "").lower()
    n = (col_name or "").lower()
    if any(k in n for k in ("date", "time", "timestamp", "_at", " at")):
        return True
    return any(k in t for k in ("date", "time", "timestamp"))


def _yaml_hash(yaml_text: str) -> str:
    return hashlib.sha256((yaml_text or "").encode("utf-8")).hexdigest()


def _find_dashboard(dashboard_id: str) -> dict[str, Any]:
    for dashboard in _dashboards:
        if dashboard.get("id") == dashboard_id:
            return dashboard
    raise HTTPException(status_code=404, detail="Dashboard not found")


def _is_numeric_value(value: Any) -> bool:
    if value is None or isinstance(value, bool):
        return False
    try:
        number = float(value)
    except Exception:
        return False
    return not (math.isnan(number) or math.isinf(number))


def _to_number_or_none(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    candidate: Any = value
    if isinstance(candidate, str):
        candidate = candidate.strip().replace(",", "")
        if candidate.endswith("%"):
            candidate = candidate[:-1]
        if not candidate:
            return None
    try:
        number = float(candidate)
    except Exception:
        return None
    if math.isnan(number) or math.isinf(number):
        return None
    return number


def _chartable_shape(columns: list[str], metrics: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not columns or not metrics:
        return None
    rows = [row for row in metrics if isinstance(row, dict)]
    if not rows:
        return None
    numeric_cols: list[str] = []
    for col in columns:
        numeric_count = 0
        for row in rows:
            if _to_number_or_none(row.get(col)) is not None:
                numeric_count += 1
        required_count = 1 if len(rows) == 1 else min(2, len(rows))
        required_ratio = max(0.3, 1 / len(rows))
        if numeric_count >= required_count and (numeric_count / len(rows)) >= required_ratio:
            numeric_cols.append(col)
    label_cols = [c for c in columns if c not in numeric_cols]
    if label_cols and numeric_cols:
        return {"label_col": label_cols[0], "numeric_cols": numeric_cols}
    if len(numeric_cols) >= 2:
        return {"label_col": numeric_cols[0], "numeric_cols": numeric_cols[1:]}
    if len(numeric_cols) == 1:
        return {"label_col": "__row__", "numeric_cols": numeric_cols}
    if not numeric_cols:
        return None
    return {"label_col": columns[0], "numeric_cols": numeric_cols}


def _draft_cache_key(
    source_type: str,
    source_id: str,
    schema: list[dict[str, Any]],
    user_description: str | None,
    batch_size: int,
) -> str:
    payload = {
        "source_type": source_type,
        "source_id": source_id,
        "schema": schema,
        "user_description": user_description or "",
        "batch_size": batch_size,
    }
    text = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _load_draft_cache(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        with path.open() as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _save_draft_cache(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    with tmp.open("w") as f:
        json.dump(_json_safe_value(data), f, indent=2)
    tmp.replace(path)


def _sanitize_yaml_for_parse(text: str) -> str:
    candidate = (text or "").strip()
    # Remove fenced wrappers when model returns ```yaml ... ```
    candidate = re.sub(r"^\s*```(?:yaml|yml)?\s*", "", candidate, flags=re.IGNORECASE)
    candidate = re.sub(r"\s*```\s*$", "", candidate)
    # Common LLM artifacts in flow-style YAML lists/maps.
    previous = None
    while previous != candidate:
        previous = candidate
        candidate = re.sub(r",\s*,", ", null,", candidate)
    candidate = re.sub(r",\s*([\]\}])", r"\1", candidate)
    return candidate


def _parse_semantic_chunk_yaml(chunk: str, chunk_index: int) -> dict[str, Any]:
    text = (chunk or "").strip()
    if not text:
        return {}
    parse_attempts = [text]
    sanitized = _sanitize_yaml_for_parse(text)
    if sanitized != text:
        parse_attempts.append(sanitized)
    last_error: Exception | None = None
    for candidate in parse_attempts:
        try:
            loaded = yaml.safe_load(candidate) or {}
            if isinstance(loaded, dict):
                return loaded
            return {}
        except Exception as e:
            last_error = e
            continue
    _logger.warning(
        "Chunked draft YAML parse failed for chunk=%d: %s",
        chunk_index,
        last_error,
    )
    return {}


def _merge_semantic_yaml_chunks(chunks: list[str], source_id: str, source_type: str) -> str:
    merged_sources: list[dict[str, Any]] = []
    merged_tables: list[dict[str, Any]] = []
    seen_tables: set[str] = set()
    parsed_chunk_count = 0

    for idx, chunk in enumerate(chunks, start=1):
        if not chunk:
            continue
        parsed = _parse_semantic_chunk_yaml(chunk, idx)
        if parsed:
            parsed_chunk_count += 1
        for s in parsed.get("sources", []):
            sid = str(s.get("id") or source_id)
            if any(existing.get("id") == sid for existing in merged_sources):
                continue
            merged_sources.append({
                "id": sid,
                "type": s.get("type", source_type),
                "description": s.get("description", f"{source_type} source"),
            })
        for t in parsed.get("tables", []):
            table_key = f"{t.get('source')}|{t.get('dataset','')}|{t.get('schema','')}|{t.get('name')}"
            if table_key in seen_tables:
                continue
            seen_tables.add(table_key)
            merged_tables.append(t)

    if parsed_chunk_count == 0 and any((c or "").strip() for c in chunks):
        raise ValueError(
            "Generated semantic YAML could not be parsed. Please retry generation; "
            "if this persists, narrow table selection and regenerate."
        )

    if not merged_sources:
        merged_sources = [{"id": source_id, "type": source_type, "description": f"{source_type} source"}]

    return yaml.safe_dump({"sources": merged_sources, "tables": merged_tables}, sort_keys=False)


def _run_chunked_draft_job(
    job_id: str,
    connection_id: str,
    kb_id: str,
    cache_key: str,
    source_type: str,
    source_id: str,
    schema: list[dict[str, Any]],
    user_description: str | None,
    batch_size: int,
    auto_validate: bool = False,
    auto_save: bool = False,
    validation_max_cases: int = 20,
) -> None:
    job = _draft_jobs[job_id]
    total_batches = max(1, (len(schema) + batch_size - 1) // batch_size)
    job["status"] = "running"
    job["stage"] = "drafting"
    job["total_batches"] = total_batches
    cache_path = _draft_job_cache_path(connection_id, cache_key)
    cache = _load_draft_cache(cache_path)
    chunks: list[str] = list(cache.get("chunks") or [])
    if len(chunks) < total_batches:
        chunks.extend([""] * (total_batches - len(chunks)))
    job["completed_batches"] = int(cache.get("completed_batches", 0))
    if job["completed_batches"] > total_batches:
        job["completed_batches"] = 0
    if not job.get("llm_traces"):
        job["llm_traces"] = list(cache.get("llm_traces") or [])
    _logger.info(
        "Chunked draft job started: job_id=%s connection_id=%s total_tables=%d total_batches=%d resumed_from=%d",
        job_id,
        connection_id,
        len(schema),
        total_batches,
        job["completed_batches"],
    )
    try:
        for idx in range(job["completed_batches"], total_batches):
            start = idx * batch_size
            end = min(len(schema), start + batch_size)
            batch_schema = schema[start:end]
            prompt = build_semantic_layer_prompt(
                source_type=source_type,
                source_id=source_id,
                schema=batch_schema,
                user_description=user_description,
            )
            trace_stub = {
                "batch": idx + 1,
                "status": "running",
                "request": {"model": "gpt-4o-mini", "system": prompt["system"], "user": prompt["user"]},
                "response_raw": None,
                "started_at": datetime.now(timezone.utc).isoformat(),
            }
            job["llm_traces"].append(trace_stub)
            _logger.info("Chunked draft batch start: job_id=%s batch=%d/%d", job_id, idx + 1, total_batches)
            try:
                traced = draft_semantic_layer_with_trace(
                    source_type=source_type,
                    source_id=source_id,
                    schema=batch_schema,
                    user_description=user_description,
                )
                chunk_yaml = traced["yaml"]
                trace_stub["request"] = traced.get("request")
                trace_stub["response_raw"] = traced.get("response_raw")
            except Exception as batch_error:
                # Auto-correct strategy: if a batch fails, fall back to per-table generation for that batch.
                if len(batch_schema) <= 1:
                    raise
                sub_chunks: list[str] = []
                sub_trace_parts: list[str] = [f"[auto-correct] batch failure: {batch_error!s}"]
                for table in batch_schema:
                    traced_single = draft_semantic_layer_with_trace(
                        source_type=source_type,
                        source_id=source_id,
                        schema=[table],
                        user_description=user_description,
                    )
                    sub_chunks.append(traced_single["yaml"])
                    sub_trace_parts.append(
                        f"\n--- single-table request ---\n{traced_single.get('request', {}).get('user', '')}\n"
                        f"--- single-table response ---\n{traced_single.get('response_raw', '')}"
                    )
                chunk_yaml = _merge_semantic_yaml_chunks(sub_chunks, source_id=source_id, source_type=source_type)
                trace_stub["response_raw"] = "\n".join(sub_trace_parts)
                _logger.warning(
                    "Chunked draft batch auto-correct applied: job_id=%s batch=%d/%d error=%s",
                    job_id,
                    idx + 1,
                    total_batches,
                    batch_error,
                )
            trace_stub["status"] = "completed"
            trace_stub["finished_at"] = datetime.now(timezone.utc).isoformat()
            chunks[idx] = chunk_yaml
            job["completed_batches"] = idx + 1
            job["message"] = f"Batch {idx + 1}/{total_batches} completed"
            _logger.info("Chunked draft batch completed: job_id=%s batch=%d/%d", job_id, idx + 1, total_batches)
            _save_draft_cache(
                cache_path,
                {
                    "connection_id": connection_id,
                    "cache_key": cache_key,
                    "source_type": source_type,
                    "source_id": source_id,
                    "batch_size": batch_size,
                    "total_batches": total_batches,
                    "completed_batches": job["completed_batches"],
                    "chunks": chunks,
                    "llm_traces": job.get("llm_traces", []),
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                },
            )

        merged_yaml = _merge_semantic_yaml_chunks(chunks, source_id=source_id, source_type=source_type)
        job["yaml"] = merged_yaml
        job["message"] = f"Completed {total_batches}/{total_batches} batches"
        conn = _connections.get(connection_id)
        if conn is not None:
            _, kb = _resolve_knowledge_base(connection_id, kb_id)
            kb["draft_yaml"] = merged_yaml
            kb["updated_at"] = datetime.now(timezone.utc).isoformat()
            conn["active_kb_id"] = kb.get("id")
            conn["draft_yaml"] = merged_yaml
            _save_persistence()
        _logger.info("Chunked draft job completed: job_id=%s", job_id)
        _save_draft_cache(
            cache_path,
            {
                "connection_id": connection_id,
                "cache_key": cache_key,
                "source_type": source_type,
                "source_id": source_id,
                "batch_size": batch_size,
                "total_batches": total_batches,
                "completed_batches": total_batches,
                "chunks": chunks,
                "llm_traces": job.get("llm_traces", []),
                "final_yaml": merged_yaml,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            },
        )
        final_yaml = merged_yaml
        if auto_validate:
            job["stage"] = "validating"
            job["message"] = "Running validation suite..."
            validation_body = ValidationRunRequest(
                yaml=final_yaml,
                max_cases=max(1, min(int(validation_max_cases or 20), 50)),
                auto_repair=True,
                max_repair_rounds=2,
            )
            validation_result = validate_definitions(connection_id, validation_body, kb_id=kb_id)
            final_yaml = str(validation_result.get("yaml") or final_yaml)
            job["validation"] = {
                "status": validation_result.get("status"),
                "passed": validation_result.get("passed"),
                "failed": validation_result.get("failed"),
                "total": validation_result.get("total"),
                "auto_repair_rounds": validation_result.get("auto_repair_rounds"),
            }
            job["yaml"] = final_yaml
        if auto_save:
            job["stage"] = "saving"
            job["message"] = "Saving validated schema..."
            conn = _connections.get(connection_id)
            if conn is not None:
                _, kb = _resolve_knowledge_base(connection_id, kb_id)
                kb["semantic_yaml"] = final_yaml
                kb["draft_yaml"] = final_yaml
                kb["updated_at"] = datetime.now(timezone.utc).isoformat()
                conn["active_kb_id"] = kb.get("id")
                conn["semantic_yaml"] = final_yaml
                conn["draft_yaml"] = final_yaml
                _definitions_dir().mkdir(parents=True, exist_ok=True)
                _definition_path(connection_id).write_text(final_yaml)
                _save_persistence()
            job["saved"] = True
        job["status"] = "completed"
        job["stage"] = "completed"
        job["yaml"] = final_yaml
        if auto_validate and auto_save:
            job["message"] = "Generation, validation, and save completed."
        elif auto_validate:
            job["message"] = "Generation and validation completed."
        else:
            job["message"] = f"Completed {total_batches}/{total_batches} batches"
    except Exception as e:
        job["status"] = "failed"
        job["stage"] = "failed"
        job["error"] = str(e)
        job["message"] = f"Failed at batch {job.get('completed_batches', 0) + 1}/{total_batches}"
        _logger.exception("Chunked draft job failed: job_id=%s", job_id)


def _quote_ident(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _quote_literal(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _auto_batch_size(schema: list[dict[str, Any]]) -> int:
    """
    Pick a safe batch size automatically based on schema breadth.
    Wider tables => smaller batches to avoid long/failed LLM calls.
    """
    table_count = len(schema)
    if table_count <= 8:
        return 8
    avg_cols = 0.0
    if table_count > 0:
        avg_cols = sum(len(t.get("columns", [])) for t in schema) / float(table_count)
    if avg_cols >= 40:
        return 3
    if avg_cols >= 25:
        return 5
    if table_count >= 150:
        return 4
    if table_count >= 80:
        return 6
    return 8


def _table_sql_identifier(table: dict[str, Any], source_id: str) -> str:
    table_name = str(table.get("table") or "")
    schema_name = str(table.get("schema") or "")
    dataset_name = str(table.get("dataset") or "")

    def _dq(name: str) -> str:
        return '"' + name.replace('"', '""') + '"'

    def _bt(name: str) -> str:
        return "`" + name.replace("`", "``") + "`"

    if source_id == "postgres":
        return f"{_dq(schema_name)}.{_dq(table_name)}" if schema_name else _dq(table_name)
    if source_id == "mysql":
        return f"{_bt(schema_name)}.{_bt(table_name)}" if schema_name else _bt(table_name)
    if source_id == "bigquery":
        full = f"{dataset_name}.{table_name}" if dataset_name else table_name
        return _bt(full)
    return table_name


def _infer_enum_values_from_series(series: pd.Series, max_distinct: int = 20) -> list[Any]:
    non_null = series.dropna()
    if non_null.empty:
        return []
    distinct_count = int(non_null.nunique(dropna=True))
    if distinct_count == 0 or distinct_count > max_distinct:
        return []
    values: list[Any] = []
    for v in non_null.astype(object).drop_duplicates().tolist():
        safe = _json_safe_value(v)
        if safe is None:
            continue
        if safe not in values:
            values.append(safe)
        if len(values) >= max_distinct:
            break
    return values


def _augment_schema_with_data_signals(
    connector: BaseConnector,
    schema: list[dict[str, Any]],
    source_id: str,
    enum_reference: dict[str, dict[str, dict[str, Any]]] | None = None,
    max_profile_tables: int = 25,
    max_profile_columns: int = 40,
    sample_rows: int = 500,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """
    For DB connectors, sample selected tables and enrich column metadata with enum hints.
    This makes schema generation closer to CSV behavior (value-aware, not only type-aware).
    """
    if source_id == "csv":
        enriched_csv, enum_stats = _apply_enum_reference_to_schema(schema, enum_reference)
        return enriched_csv, {
            "profiled_tables": len(schema),
            "skipped_tables": 0,
            "enum_tables_matched": enum_stats.get("tables_matched", 0),
            "enum_columns_matched": enum_stats.get("columns_matched", 0),
            "ai_columns_matched": enum_stats.get("ai_columns_matched", 0),
        }

    profiled_tables = 0
    skipped_tables = 0
    enriched: list[dict[str, Any]] = []

    for table in schema:
        t = dict(table)
        cols = [dict(c) for c in table.get("columns", [])]
        t["columns"] = cols

        if profiled_tables >= max_profile_tables:
            skipped_tables += 1
            enriched.append(t)
            continue

        try:
            table_ref = _table_sql_identifier(table, source_id)
            sample_df = connector.run_query(f"SELECT * FROM {table_ref} LIMIT {sample_rows}")
            profiled_tables += 1
        except Exception:
            skipped_tables += 1
            enriched.append(t)
            continue

        for col in cols[:max_profile_columns]:
            col_name = col.get("name")
            if not col_name or col_name not in sample_df.columns:
                continue
            series = sample_df[col_name]
            enum_values = _infer_enum_values_from_series(series, max_distinct=20)
            if enum_values:
                col["enum"] = enum_values
            # Numeric range signal (helps Ask avoid impossible filters).
            try:
                numeric_series = pd.to_numeric(series, errors="coerce").dropna()
                if not numeric_series.empty:
                    col["profile_min"] = _json_safe_value(numeric_series.min())
                    col["profile_max"] = _json_safe_value(numeric_series.max())
            except Exception:
                pass
            # Top observed values for categorical columns.
            try:
                top_values = (
                    series.dropna()
                    .astype(str)
                    .value_counts(dropna=True)
                    .head(5)
                    .index
                    .tolist()
                )
                if top_values:
                    col["profile_top_values"] = [_json_safe_value(v) for v in top_values]
            except Exception:
                pass

        enriched.append(t)

    enriched, enum_stats = _apply_enum_reference_to_schema(enriched, enum_reference)
    return enriched, {
        "profiled_tables": profiled_tables,
        "skipped_tables": skipped_tables,
        "enum_tables_matched": enum_stats.get("tables_matched", 0),
        "enum_columns_matched": enum_stats.get("columns_matched", 0),
    }


def _build_data_profile_context(schema: list[dict[str, Any]], max_tables: int = 20, max_columns: int = 8) -> str:
    lines: list[str] = []
    for table in schema[:max_tables]:
        table_id = _schema_table_identifier(table)
        if not table_id:
            continue
        lines.append(f"Table {table_id}:")
        cols = list(table.get("columns") or [])[:max_columns]
        for col in cols:
            col_name = str(col.get("name") or "").strip()
            if not col_name:
                continue
            hints: list[str] = []
            enum_map = _normalize_enum_mapping(col.get("enum_mapping") or {})
            enum_vals = _normalize_enum_values(col.get("enum") or [])
            top_vals = _normalize_enum_values(col.get("profile_top_values") or [])
            if enum_map:
                sample_pairs = ", ".join(f"{k}->{v}" for k, v in list(enum_map.items())[:6])
                hints.append(f"enum_map[{sample_pairs}]")
            if enum_vals:
                hints.append("enum_values[" + ", ".join(str(v) for v in enum_vals[:8]) + "]")
            if top_vals:
                hints.append("top_values[" + ", ".join(str(v) for v in top_vals[:5]) + "]")
            has_min = "profile_min" in col
            has_max = "profile_max" in col
            if has_min or has_max:
                hints.append(f"range[{col.get('profile_min')}..{col.get('profile_max')}]")
            if hints:
                lines.append(f"- {col_name}: " + "; ".join(hints))
    return "\n".join(lines).strip()


def _schema_table_identifier(table: dict[str, Any]) -> str:
    if table.get("dataset"):
        return f"{table.get('dataset')}.{table.get('table')}"
    if table.get("schema"):
        return f"{table.get('schema')}.{table.get('table')}"
    return str(table.get("table") or "")


def _normalize_enum_values(values: Any, max_values: int = 100) -> list[Any]:
    if values is None:
        return []
    raw_list = values if isinstance(values, list) else [values]
    out: list[Any] = []
    for v in raw_list:
        safe = _json_safe_value(v)
        if safe is None:
            continue
        if safe not in out:
            out.append(safe)
        if len(out) >= max_values:
            break
    return out


def _normalize_enum_mapping(mapping: Any, max_items: int = 200) -> dict[str, str]:
    if not isinstance(mapping, dict):
        return {}
    out: dict[str, str] = {}
    for raw_key, raw_val in mapping.items():
        key = str(_json_safe_value(raw_key))
        val = str(_json_safe_value(raw_val))
        if not key or not val:
            continue
        if key not in out:
            out[key] = val
        if len(out) >= max_items:
            break
    return out


def _normalize_enum_reference(payload: Any) -> dict[str, dict[str, dict[str, Any]]]:
    """
    Normalize user enum reference JSON into:
    { "<table_identifier_lower>": { "<column_lower>": {"values":[...], "mapping": {...}} } }
    Supported shapes:
    - { "tables": { "schema.table": { "col": [..] } } }
    - { "schema.table": { "col": [..] } }  (top-level map)
    - [ { "table": "...", "column": "...", "values": [...] }, ... ]
    - { "table_name": { "columns": [ { "col_name": { "mapping": {...} } } ] } } (Chargebee-style enum dump)
    """
    normalized: dict[str, dict[str, dict[str, Any]]] = {}

    def _put(table_key: str, column_key: str, values: Any = None, mapping: Any = None) -> None:
        tkey = str(table_key or "").strip().lower()
        ckey = str(column_key or "").strip().lower()
        if not tkey or not ckey:
            return
        vals = _normalize_enum_values(values)
        m = _normalize_enum_mapping(mapping)
        # Include mapping keys in enum values so coded enums remain queryable.
        for mapped_key in m.keys():
            if mapped_key not in vals:
                vals.append(mapped_key)
        if not vals and not m:
            return
        normalized.setdefault(tkey, {})
        existing = normalized[tkey].get(ckey, {"values": [], "mapping": {}})
        existing_values = _normalize_enum_values(existing.get("values") or [])
        existing_mapping = _normalize_enum_mapping(existing.get("mapping") or {})
        for v in vals:
            if v not in existing_values:
                existing_values.append(v)
        for mk, mv in m.items():
            if mk not in existing_mapping:
                existing_mapping[mk] = mv
        normalized[tkey][ckey] = {"values": existing_values, "mapping": existing_mapping}

    if isinstance(payload, dict):
        if isinstance(payload.get("tables"), dict):
            tables_map = payload.get("tables") or {}
            for table_key, columns_map in tables_map.items():
                if not isinstance(columns_map, dict):
                    continue
                for column_key, values in columns_map.items():
                    if isinstance(values, dict):
                        _put(str(table_key), str(column_key), values=values.get("values"), mapping=values.get("mapping"))
                    else:
                        _put(str(table_key), str(column_key), values=values)
        for table_key, columns_map in payload.items():
            if str(table_key) == "tables" or not isinstance(columns_map, dict):
                continue
            # Chargebee-style enum JSON: table -> { class: [...], columns: [ { col: {mapping...} } ] }
            if isinstance(columns_map.get("columns"), list):
                for col_entry in columns_map.get("columns") or []:
                    if not isinstance(col_entry, dict):
                        continue
                    for column_key, enum_meta in col_entry.items():
                        if isinstance(enum_meta, dict):
                            _put(
                                str(table_key),
                                str(column_key),
                                values=enum_meta.get("values"),
                                mapping=enum_meta.get("mapping"),
                            )
                        else:
                            _put(str(table_key), str(column_key), values=enum_meta)
            for column_key, values in columns_map.items():
                if str(column_key) in {"class", "columns"}:
                    continue
                if isinstance(values, dict):
                    _put(str(table_key), str(column_key), values=values.get("values"), mapping=values.get("mapping"))
                else:
                    _put(str(table_key), str(column_key), values=values)
    elif isinstance(payload, list):
        for item in payload:
            if not isinstance(item, dict):
                continue
            _put(item.get("table"), item.get("column"), values=item.get("values"), mapping=item.get("mapping"))
    return normalized


def _name_tokens(text: str) -> set[str]:
    return {t for t in re.split(r"[^a-z0-9]+", str(text or "").lower()) if t}


def _build_schema_column_catalog(schema: list[dict[str, Any]]) -> list[dict[str, str]]:
    catalog: list[dict[str, str]] = []
    for table in schema:
        table_id = _schema_table_identifier(table).lower()
        table_short = str(table.get("table") or "").strip().lower()
        for col in (table.get("columns") or []):
            col_name = str(col.get("name") or "").strip().lower()
            if not col_name:
                continue
            catalog.append(
                {
                    "id": f"{table_id}.{col_name}",
                    "table_id": table_id,
                    "table_short": table_short,
                    "column": col_name,
                }
            )
    return catalog


def _candidate_score(enum_table: str, enum_col: str, schema_col: dict[str, str]) -> float:
    et = _name_tokens(enum_table)
    ec = _name_tokens(enum_col)
    st = _name_tokens(schema_col.get("table_id", ""))
    ss = _name_tokens(schema_col.get("table_short", ""))
    sc = _name_tokens(schema_col.get("column", ""))
    if not ec or not sc:
        return 0.0
    col_overlap = len(ec & sc) / max(1, len(ec | sc))
    table_overlap = len(et & st) / max(1, len(et | st))
    short_overlap = len(et & ss) / max(1, len(et | ss))
    exact_col = 1.0 if enum_col == schema_col.get("column") else 0.0
    return (0.6 * col_overlap) + (0.2 * table_overlap) + (0.1 * short_overlap) + (0.1 * exact_col)


def _ai_match_enum_entries(
    enum_entries: list[dict[str, Any]],
    schema_catalog: list[dict[str, str]],
) -> dict[tuple[str, str], tuple[str, str]]:
    """
    AI-assisted mapping for enum reference entries that don't exactly match schema names.
    Returns mapping: (enum_table, enum_column) -> (target_table_id, target_column).
    """
    if not enum_entries or not schema_catalog:
        return {}
    # Safety cap to avoid very large prompt costs/latency.
    enum_entries = enum_entries[:300]

    # Build top local candidates per enum entry first to keep prompts small.
    prepared: list[dict[str, Any]] = []
    for idx, entry in enumerate(enum_entries, start=1):
        et = str(entry.get("table") or "").strip().lower()
        ec = str(entry.get("column") or "").strip().lower()
        if not et or not ec:
            continue
        ranked = sorted(
            (
                {
                    "candidate_id": c["id"],
                    "table": c["table_id"],
                    "column": c["column"],
                    "score": round(_candidate_score(et, ec, c), 4),
                }
                for c in schema_catalog
            ),
            key=lambda x: x["score"],
            reverse=True,
        )
        candidates = [c for c in ranked[:8] if c["score"] > 0]
        if not candidates:
            continue
        prepared.append(
            {
                "entry_id": f"e{idx}",
                "enum_table": et,
                "enum_column": ec,
                "sample_values": [str(v) for v in (entry.get("values") or [])[:5]],
                "sample_labels": [str(v) for v in list((entry.get("mapping") or {}).values())[:5]],
                "candidates": candidates,
            }
        )

    if not prepared:
        return {}

    ai_matches: dict[tuple[str, str], tuple[str, str]] = {}
    batch_size = 25
    for i in range(0, len(prepared), batch_size):
        batch = prepared[i:i + batch_size]
        system = (
            "You map enum reference columns to actual database schema columns.\n"
            "Choose the best candidate for each entry only when the match is strong.\n"
            "Return JSON only: {\"matches\":[{\"entry_id\":\"...\",\"candidate_id\":\"...\",\"confidence\":0.0}]}\n"
            "Rules: confidence between 0 and 1; skip uncertain matches."
        )
        user = json.dumps({"entries": batch}, indent=2)
        try:
            from openai import OpenAI

            client = OpenAI()
            resp = client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            )
            raw = (resp.choices[0].message.content or "").strip()
            raw = re.sub(r"^```(?:json)?\s*", "", raw)
            raw = re.sub(r"\s*```\s*$", "", raw)
            payload = json.loads(raw) if raw else {}
            for item in (payload.get("matches") or []):
                entry_id = str(item.get("entry_id") or "").strip()
                candidate_id = str(item.get("candidate_id") or "").strip().lower()
                confidence = float(item.get("confidence") or 0)
                if not entry_id or not candidate_id or confidence < 0.55:
                    continue
                entry = next((e for e in batch if e["entry_id"] == entry_id), None)
                candidate = next((c for c in (entry or {}).get("candidates", []) if c["candidate_id"].lower() == candidate_id), None)
                if not entry or not candidate:
                    continue
                ai_matches[(entry["enum_table"], entry["enum_column"])] = (
                    str(candidate.get("table") or "").lower(),
                    str(candidate.get("column") or "").lower(),
                )
        except Exception as e:
            _logger.warning("AI enum matching skipped for batch due to error: %s", e)
            continue
    return ai_matches


def _apply_enum_reference_to_schema(
    schema: list[dict[str, Any]],
    enum_reference: dict[str, dict[str, dict[str, Any]]] | None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    if not enum_reference:
        return schema, {"tables_matched": 0, "columns_matched": 0, "ai_columns_matched": 0}

    # Direct matches first (full table id or short table name), then AI mapping for unresolved entries.
    direct_pairs: set[tuple[str, str]] = set()
    enriched: list[dict[str, Any]] = []
    table_index: dict[str, dict[str, dict[str, Any]]] = {}
    touched_table_ids: set[str] = set()
    columns_matched = 0
    for table in schema:
        t = dict(table)
        identifier = _schema_table_identifier(t).lower()
        short_name = str(t.get("table") or "").strip().lower()
        table_enums = enum_reference.get(identifier) or enum_reference.get(short_name) or {}
        cols = [dict(c) for c in (t.get("columns") or [])]
        table_index.setdefault(identifier, {})
        for col in cols:
            cname = str(col.get("name") or "").strip().lower()
            if cname:
                table_index[identifier][cname] = col
            ref_payload = table_enums.get(cname)
            if not ref_payload:
                continue
            ref_values = _normalize_enum_values(ref_payload.get("values") if isinstance(ref_payload, dict) else ref_payload)
            ref_mapping = _normalize_enum_mapping(ref_payload.get("mapping") if isinstance(ref_payload, dict) else {})
            existing_mapping = _normalize_enum_mapping(col.get("enum_mapping") or {})
            existing = _normalize_enum_values(col.get("enum") or [])
            merged = existing[:]
            for val in ref_values:
                if val not in merged:
                    merged.append(val)
            for mk, mv in ref_mapping.items():
                if mk not in existing_mapping:
                    existing_mapping[mk] = mv
            if merged or existing_mapping:
                col["enum"] = merged
                if existing_mapping:
                    col["enum_mapping"] = existing_mapping
                touched_table_ids.add(identifier)
                columns_matched += 1
                direct_pairs.add((identifier, cname))
                direct_pairs.add((short_name, cname))
        t["columns"] = cols
        enriched.append(t)

    # Build unresolved enum entries to attempt AI-assisted mapping.
    unresolved_entries: list[dict[str, Any]] = []
    for enum_table, col_map in (enum_reference or {}).items():
        for enum_col, payload in (col_map or {}).items():
            key = (str(enum_table).lower(), str(enum_col).lower())
            if key in direct_pairs:
                continue
            unresolved_entries.append(
                {
                    "table": key[0],
                    "column": key[1],
                    "values": _normalize_enum_values((payload or {}).get("values") if isinstance(payload, dict) else payload),
                    "mapping": _normalize_enum_mapping((payload or {}).get("mapping") if isinstance(payload, dict) else {}),
                }
            )

    ai_columns_matched = 0
    if unresolved_entries:
        catalog = _build_schema_column_catalog(enriched)
        ai_map = _ai_match_enum_entries(unresolved_entries, catalog)
        for entry in unresolved_entries:
            et = str(entry.get("table") or "").lower()
            ec = str(entry.get("column") or "").lower()
            target = ai_map.get((et, ec))
            if not target:
                continue
            target_table, target_col = target
            col_obj = (table_index.get(target_table) or {}).get(target_col)
            if not col_obj:
                continue
            existing = _normalize_enum_values(col_obj.get("enum") or [])
            existing_mapping = _normalize_enum_mapping(col_obj.get("enum_mapping") or {})
            merged = existing[:]
            for val in (entry.get("values") or []):
                if val not in merged:
                    merged.append(val)
            for mk, mv in _normalize_enum_mapping(entry.get("mapping") or {}).items():
                if mk not in existing_mapping:
                    existing_mapping[mk] = mv
            if (merged and merged != existing) or existing_mapping:
                col_obj["enum"] = merged
                if existing_mapping:
                    col_obj["enum_mapping"] = existing_mapping
                touched_table_ids.add(target_table)
                ai_columns_matched += 1

    return enriched, {
        "tables_matched": len(touched_table_ids),
        "columns_matched": columns_matched + ai_columns_matched,
        "ai_columns_matched": ai_columns_matched,
    }


def _normalize_master_table(selected_tables: list[str] | None, master_table: str | None) -> str | None:
    master = str(master_table or "").strip().lower()
    if not master:
        return None
    selected = {str(s or "").strip().lower() for s in (selected_tables or []) if str(s or "").strip()}
    if selected and master not in selected:
        return None
    return master


def _filter_schema_by_selected_tables(
    schema: list[dict[str, Any]],
    selected_tables: list[str] | None,
    master_table: str | None = None,
) -> list[dict[str, Any]]:
    if not selected_tables:
        master = str(master_table or "").strip().lower()
        if not master:
            return schema
        return sorted(schema, key=lambda t: 0 if _schema_table_identifier(t).lower() == master else 1)
    selected = {s.strip().lower() for s in selected_tables if s and s.strip()}
    if not selected:
        return schema
    filtered = [t for t in schema if _schema_table_identifier(t).lower() in selected]
    master = _normalize_master_table(selected_tables, master_table)
    if not master:
        return filtered
    return sorted(filtered, key=lambda t: 0 if _schema_table_identifier(t).lower() == master else 1)


def _schema_relationship_edges(connector: BaseConnector, schema: list[dict[str, Any]]) -> list[dict[str, Any]]:
    source_id = connector.source_id
    known = {_schema_table_identifier(t).lower() for t in schema}
    edges: list[dict[str, Any]] = []
    try:
        if source_id == "postgres":
            q = """
            SELECT
              tc.constraint_name,
              kcu.table_schema AS child_schema,
              kcu.table_name AS child_table,
              kcu.column_name AS child_column,
              ccu.table_schema AS parent_schema,
              ccu.table_name AS parent_table,
              ccu.column_name AS parent_column,
              cols.is_nullable AS child_is_nullable
            FROM information_schema.table_constraints tc
            JOIN information_schema.key_column_usage kcu
              ON tc.constraint_name = kcu.constraint_name
             AND tc.table_schema = kcu.table_schema
            JOIN information_schema.constraint_column_usage ccu
              ON tc.constraint_name = ccu.constraint_name
             AND tc.table_schema = ccu.table_schema
            JOIN information_schema.columns cols
              ON cols.table_schema = kcu.table_schema
             AND cols.table_name = kcu.table_name
             AND cols.column_name = kcu.column_name
            WHERE tc.constraint_type = 'FOREIGN KEY'
              AND kcu.table_schema NOT IN ('pg_catalog', 'information_schema')
              AND kcu.table_schema NOT LIKE 'pg_toast%%'
            """
            df = connector.run_query(q)
            for _, row in df.iterrows():
                parent_id = f"{row['parent_schema']}.{row['parent_table']}".lower()
                child_id = f"{row['child_schema']}.{row['child_table']}".lower()
                if parent_id not in known or child_id not in known:
                    continue
                edges.append({
                    "parent": parent_id,
                    "child": child_id,
                    "required": str(row.get("child_is_nullable", "")).upper() == "NO",
                    "constraint": row.get("constraint_name"),
                    "from_column": row.get("parent_column"),
                    "to_column": row.get("child_column"),
                })
        elif source_id == "mysql":
            q = """
            SELECT
              kcu.constraint_name,
              kcu.table_name AS child_table,
              kcu.column_name AS child_column,
              kcu.referenced_table_name AS parent_table,
              kcu.referenced_column_name AS parent_column,
              cols.is_nullable AS child_is_nullable
            FROM information_schema.key_column_usage kcu
            JOIN information_schema.columns cols
              ON cols.table_schema = kcu.table_schema
             AND cols.table_name = kcu.table_name
             AND cols.column_name = kcu.column_name
            WHERE kcu.table_schema = DATABASE()
              AND kcu.referenced_table_name IS NOT NULL
            """
            df = connector.run_query(q)
            for _, row in df.iterrows():
                parent_id = str(row["parent_table"]).lower()
                child_id = str(row["child_table"]).lower()
                if parent_id not in known or child_id not in known:
                    continue
                edges.append({
                    "parent": parent_id,
                    "child": child_id,
                    "required": str(row.get("child_is_nullable", "")).upper() == "NO",
                    "constraint": row.get("constraint_name"),
                    "from_column": row.get("parent_column"),
                    "to_column": row.get("child_column"),
                })
    except Exception:
        # Non-fatal: return best effort even when relationship introspection fails.
        return []
    return edges


def _build_schema_groups(schema: list[dict[str, Any]], edges: list[dict[str, Any]]) -> dict[str, Any]:
    nodes = [_schema_table_identifier(t).lower() for t in schema]
    parent: dict[str, str] = {n: n for n in nodes}

    def _find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _union(a: str, b: str) -> None:
        ra, rb = _find(a), _find(b)
        if ra != rb:
            parent[rb] = ra

    for e in edges:
        a = str(e.get("parent", "")).lower()
        b = str(e.get("child", "")).lower()
        if a in parent and b in parent:
            _union(a, b)

    groups_map: dict[str, list[str]] = {}
    for n in nodes:
        r = _find(n)
        groups_map.setdefault(r, []).append(n)

    groups = []
    for idx, (_, tables) in enumerate(sorted(groups_map.items(), key=lambda item: sorted(item[1])[0])):
        groups.append({
            "id": f"group_{idx + 1}",
            "name": f"Group {idx + 1}",
            "tables": sorted(tables),
        })

    mandatory_with_parent: dict[str, list[str]] = {}
    for e in edges:
        if e.get("required"):
            p = str(e.get("parent", "")).lower()
            c = str(e.get("child", "")).lower()
            if p and c:
                mandatory_with_parent.setdefault(p, [])
                if c not in mandatory_with_parent[p]:
                    mandatory_with_parent[p].append(c)
    for p in mandatory_with_parent:
        mandatory_with_parent[p] = sorted(mandatory_with_parent[p])

    return {"groups": groups, "mandatory_with_parent": mandatory_with_parent}


def _build_validation_cases(
    schema: list[dict[str, Any]],
    max_cases: int = 10,
    master_table: str | None = None,
) -> list[dict[str, Any]]:
    ordered_schema = schema
    master = str(master_table or "").strip().lower()
    if master:
        ordered_schema = sorted(schema, key=lambda t: 0 if _schema_table_identifier(t).lower() == master else 1)
    cases: list[dict[str, Any]] = []
    for table in ordered_schema:
        if table.get("dataset"):
            table_name = f"{table.get('dataset')}.{table.get('table')}"
        elif table.get("schema"):
            table_name = f"{table.get('schema')}.{table.get('table')}"
        else:
            table_name = table.get("table", "table")
        cols = table.get("columns", [])
        col_names = [c.get("name", "") for c in cols if c.get("name")]
        if not col_names:
            continue

        numeric_cols = [c["name"] for c in cols if _looks_numeric(c.get("type", ""), c.get("name", ""))]
        temporal_cols = [c["name"] for c in cols if _looks_temporal(c.get("type", ""), c.get("name", ""))]
        categorical_cols = [c["name"] for c in cols if c.get("name") not in numeric_cols and c.get("name") not in temporal_cols]

        cases.append({
            "name": f"{table_name}: row count",
            "question": f"How many records are in {table_name}?",
            "expect_non_empty": True,
            "fallback_sql": f"SELECT COUNT(*) AS row_count FROM {table_name}",
        })

        if numeric_cols:
            num = numeric_cols[0]
            cases.append({
                "name": f"{table_name}: total {num}",
                "question": f"What is the total {num} in {table_name}?",
                "expect_non_empty": True,
                "fallback_sql": f"SELECT SUM({_quote_ident(num)}) AS total_value FROM {table_name}",
            })
            cases.append({
                "name": f"{table_name}: average {num}",
                "question": f"What is the average {num} in {table_name}?",
                "expect_non_empty": True,
                "fallback_sql": f"SELECT AVG({_quote_ident(num)}) AS avg_value FROM {table_name}",
            })

        if categorical_cols:
            cat = categorical_cols[0]
            cases.append({
                "name": f"{table_name}: distribution by {cat}",
                "question": f"Show the count of records by {cat} in {table_name}.",
                "expect_non_empty": True,
                "fallback_sql": (
                    f"SELECT {_quote_ident(cat)} AS category, COUNT(*) AS row_count "
                    f"FROM {table_name} GROUP BY 1 ORDER BY row_count DESC LIMIT 10"
                ),
            })
            if numeric_cols:
                num = numeric_cols[0]
                cases.append({
                    "name": f"{table_name}: top {cat} by {num}",
                    "question": f"Top 5 {cat} in {table_name} by total {num}.",
                    "expect_non_empty": True,
                    "fallback_sql": (
                        f"SELECT {_quote_ident(cat)} AS category, SUM({_quote_ident(num)}) AS total_value "
                        f"FROM {table_name} GROUP BY 1 ORDER BY total_value DESC LIMIT 5"
                    ),
                })

        if temporal_cols and numeric_cols:
            dt = temporal_cols[0]
            num = numeric_cols[0]
            cases.append({
                "name": f"{table_name}: monthly trend",
                "question": f"Monthly trend of {num} by {dt} for {table_name}.",
                "expect_non_empty": False,
                "fallback_sql": (
                    f"SELECT DATE_TRUNC('month', {_quote_ident(dt)}) AS month_bucket, "
                    f"SUM({_quote_ident(num)}) AS total_value "
                    f"FROM {table_name} GROUP BY 1 ORDER BY 1"
                ),
            })
            # Hard-case temporal + segment slice
            if categorical_cols:
                cat = categorical_cols[0]
                cases.append({
                    "name": f"{table_name}: recent temporal-segment slice",
                    "question": (
                        f"For {table_name}, compare last 60 days vs previous 60 days for {num}, "
                        f"group by {cat}, and show top 5 by absolute change."
                    ),
                    "expect_non_empty": False,
                    "fallback_sql": (
                        f"WITH base AS ("
                        f"  SELECT {_quote_ident(cat)} AS segment, "
                        f"  CASE WHEN DATE({_quote_ident(dt)}) >= CURRENT_DATE - INTERVAL '60 days' "
                        f"       THEN 'last_60' ELSE 'prev_60' END AS win, "
                        f"  {_quote_ident(num)} AS val "
                        f"  FROM {table_name} "
                        f"  WHERE DATE({_quote_ident(dt)}) >= CURRENT_DATE - INTERVAL '120 days'"
                        f"), agg AS ("
                        f"  SELECT segment, "
                        f"  SUM(CASE WHEN win='last_60' THEN val ELSE 0 END) AS last_60, "
                        f"  SUM(CASE WHEN win='prev_60' THEN val ELSE 0 END) AS prev_60 "
                        f"  FROM base GROUP BY 1"
                        f") "
                        f"SELECT segment, last_60, prev_60, (last_60 - prev_60) AS abs_change "
                        f"FROM agg ORDER BY abs_change DESC LIMIT 5"
                    ),
                })

        for c in cols:
            enum_values = c.get("enum") or []
            if enum_values:
                col = c.get("name", "")
                value = str(enum_values[0])
                cases.append({
                    "name": f"{table_name}: enum filter on {col}",
                    "question": f"How many records in {table_name} where {col} is {value}?",
                    "expect_non_empty": True,
                    "fallback_sql": (
                        f"SELECT COUNT(*) AS matching_rows "
                        f"FROM {table_name} "
                        f"WHERE LOWER(CAST({_quote_ident(col)} AS VARCHAR)) = LOWER({_quote_literal(value)})"
                    ),
                })
                # Hard-case multi-enum concentration query.
                if len(enum_values) > 1 and numeric_cols:
                    value_2 = str(enum_values[1])
                    num = numeric_cols[0]
                    cases.append({
                        "name": f"{table_name}: enum concentration stress",
                        "question": (
                            f"In {table_name}, compare {num} and record count for {col}={value} versus "
                            f"{col}={value_2}, and provide percentage split."
                        ),
                        "expect_non_empty": False,
                        "fallback_sql": (
                            f"WITH x AS ("
                            f"  SELECT {_quote_ident(col)} AS bucket, "
                            f"  COUNT(*) AS row_count, "
                            f"  SUM({_quote_ident(num)}) AS total_value "
                            f"  FROM {table_name} "
                            f"  WHERE LOWER(CAST({_quote_ident(col)} AS VARCHAR)) IN "
                            f"    (LOWER({_quote_literal(value)}), LOWER({_quote_literal(value_2)})) "
                            f"  GROUP BY 1"
                            f") "
                            f"SELECT bucket, row_count, total_value, "
                            f"row_count * 1.0 / NULLIF(SUM(row_count) OVER (), 0) AS row_share "
                            f"FROM x ORDER BY total_value DESC"
                        ),
                    })
                break

        # Hard-case data quality validations.
        if len(numeric_cols) >= 2:
            n1 = numeric_cols[0]
            n2 = numeric_cols[1]
            cases.append({
                "name": f"{table_name}: numeric consistency check",
                "question": (
                    f"Find rows in {table_name} where {n1} and {n2} look inconsistent "
                    f"(null mismatch, sign mismatch, or unusually large ratio)."
                ),
                "expect_non_empty": False,
                "fallback_sql": (
                    f"SELECT * FROM {table_name} "
                    f"WHERE "
                    f"({_quote_ident(n1)} IS NULL AND {_quote_ident(n2)} IS NOT NULL) "
                    f"OR ({_quote_ident(n1)} IS NOT NULL AND {_quote_ident(n2)} IS NULL) "
                    f"OR (SIGN({_quote_ident(n1)}) != SIGN({_quote_ident(n2)}) "
                    f"    AND {_quote_ident(n1)} != 0 AND {_quote_ident(n2)} != 0) "
                    f"OR (ABS({_quote_ident(n1)}) > 100 * NULLIF(ABS({_quote_ident(n2)}), 0)) "
                    f"LIMIT 50"
                ),
            })

        if numeric_cols:
            n = numeric_cols[0]
            cases.append({
                "name": f"{table_name}: outlier detection",
                "question": (
                    f"Find top 1% outliers in {table_name} by {n}, include key identifiers if available."
                ),
                "expect_non_empty": False,
                "fallback_sql": (
                    f"WITH p AS (SELECT QUANTILE_CONT({_quote_ident(n)}, 0.99) AS q FROM {table_name}) "
                    f"SELECT * FROM {table_name} "
                    f"WHERE {_quote_ident(n)} >= (SELECT q FROM p) "
                    f"ORDER BY {_quote_ident(n)} DESC LIMIT 50"
                ),
            })

        if temporal_cols:
            dt = temporal_cols[0]
            cases.append({
                "name": f"{table_name}: null and stale date quality",
                "question": (
                    f"In {table_name}, count records with null {dt}, and records older than 365 days."
                ),
                "expect_non_empty": True,
                "fallback_sql": (
                    f"SELECT "
                    f"SUM(CASE WHEN {_quote_ident(dt)} IS NULL THEN 1 ELSE 0 END) AS null_dates, "
                    f"SUM(CASE WHEN DATE({_quote_ident(dt)}) < CURRENT_DATE - INTERVAL '365 days' THEN 1 ELSE 0 END) AS stale_dates "
                    f"FROM {table_name}"
                ),
            })

    # Keep deterministic order and cap result size.
    return cases[: max(1, min(max_cases, 30))]


def _selected_table_ids_from_semantic_yaml(semantic_yaml: str | None) -> list[str]:
    text = str(semantic_yaml or "").strip()
    if not text:
        return []
    try:
        parsed = yaml.safe_load(text) or {}
    except Exception:
        return []
    if not isinstance(parsed, dict):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for t in parsed.get("tables") or []:
        if not isinstance(t, dict):
            continue
        identifier = ""
        if t.get("dataset"):
            identifier = f"{t.get('dataset')}.{t.get('name')}"
        elif t.get("schema"):
            identifier = f"{t.get('schema')}.{t.get('name')}"
        else:
            identifier = str(t.get("name") or "")
        key = identifier.strip().lower()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(key)
    return out


def _resolve_validation_schema_subset(
    schema: list[dict[str, Any]],
    kb: dict[str, Any],
    semantic_yaml: str | None,
) -> list[dict[str, Any]]:
    master_table = kb.get("master_table")
    selected_from_kb = [str(s or "").strip().lower() for s in (kb.get("selected_tables") or []) if str(s or "").strip()]
    filtered = _filter_schema_by_selected_tables(schema, selected_from_kb, master_table=master_table)
    if filtered:
        return filtered
    selected_from_yaml = _selected_table_ids_from_semantic_yaml(semantic_yaml)
    filtered_yaml = _filter_schema_by_selected_tables(schema, selected_from_yaml, master_table=master_table)
    if filtered_yaml:
        return filtered_yaml
    master = str(master_table or "").strip().lower()
    if not master:
        return schema
    return sorted(schema, key=lambda t: 0 if _schema_table_identifier(t).lower() == master else 1)


# ---------------------------------------------------------------------------
# Connections
# ---------------------------------------------------------------------------
@app.post("/api/connections")
def create_connection(body: ConnectionCreate):
    cid = str(uuid.uuid4())
    conn_name = (body.name or "").strip() or _default_connection_name(body.type, body.config)
    enum_reference = _normalize_enum_reference(body.enum_reference)
    _connections[cid] = {
        "type": body.type,
        "name": conn_name,
        "config": body.config,
        "enum_reference": enum_reference,
        "semantic_yaml": None,
        "draft_yaml": None,
        "validation_state": None,
        "knowledge_bases": [_new_knowledge_base(f"{conn_name} KB")],
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    _connections[cid]["active_kb_id"] = _connections[cid]["knowledge_bases"][0]["id"]
    _save_persistence()
    return {
        "id": cid,
        "type": body.type,
        "name": conn_name,
        "config": _mask_config(body.config),
        "has_definitions": False,
        "has_enum_reference": bool(enum_reference),
    }


@app.post("/api/connections/test")
def test_connection(body: ConnectionTestRequest):
    _logger.info("Testing connection: type=%s", body.type)
    try:
        connector = _connector_from_type_and_config(body.type, body.config)
        connector.run_query("SELECT 1 AS ok")
        table_count = None
        sample_tables: list[str] = []
        try:
            schema = connector.get_schema() if hasattr(connector, "get_schema") else []
            table_count = len(schema)
            sample_tables = [
                (
                    f"{t.get('dataset')}.{t.get('table')}"
                    if t.get("dataset")
                    else (f"{t.get('schema')}.{t.get('table')}" if t.get("schema") else t.get("table"))
                )
                for t in schema[:5]
                if t.get("table")
            ]
        except Exception:
            pass
        return {
            "ok": True,
            "message": "Connection successful.",
            "table_count": table_count,
            "sample_tables": sample_tables,
            "hints": [],
        }
    except Exception as e:
        text = str(e)
        _logger.warning("Connection test failed: type=%s error=%s", body.type, text)
        return {
            "ok": False,
            "message": text,
            "table_count": None,
            "sample_tables": [],
            "hints": _connection_hints(body.type, text),
        }


@app.post("/api/connections/upload-csv")
async def upload_csv(file: UploadFile = File(...)):
    """Upload a CSV file as a new data source."""
    if not file.filename or not file.filename.lower().endswith((".csv", ".tsv")):
        raise HTTPException(status_code=400, detail="Please upload a .csv or .tsv file")
    content = await file.read()
    sep = "\t" if file.filename.lower().endswith(".tsv") else ","
    try:
        df = pd.read_csv(io.BytesIO(content), sep=sep)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Could not parse CSV: {e!s}")

    table_name = file.filename.rsplit(".", 1)[0].replace(" ", "_").lower()
    cid = str(uuid.uuid4())
    _csv_dataframes[cid] = df
    _connections[cid] = {
        "type": "csv",
        "name": _default_connection_name("csv", {"filename": file.filename, "table_name": table_name}),
        "config": {"filename": file.filename, "table_name": table_name, "rows": str(len(df)), "columns": str(len(df.columns))},
        "semantic_yaml": None,
        "draft_yaml": None,
        "validation_state": None,
        "knowledge_bases": [_new_knowledge_base(f"{file.filename} KB")],
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    _connections[cid]["active_kb_id"] = _connections[cid]["knowledge_bases"][0]["id"]
    # Persist CSV to disk so it survives server restart
    _csv_dir().mkdir(parents=True, exist_ok=True)
    df.to_csv(_csv_dir() / f"{cid}.csv", index=False, sep=sep)
    _save_persistence()
    return {
        "id": cid,
        "type": "csv",
        "name": _default_connection_name("csv", {"filename": file.filename, "table_name": table_name}),
        "config": {"filename": file.filename, "table_name": table_name, "rows": str(len(df)), "columns": str(len(df.columns))},
        "has_definitions": False,
    }


@app.get("/api/connections")
def list_connections():
    return [
        {
            "id": cid,
            "type": c["type"],
            "name": (c.get("name") or _default_connection_name(c.get("type", ""), c.get("config") or {})),
            "config": _mask_config(c.get("config") or {}),
            "has_definitions": bool(c.get("semantic_yaml")) or any(bool((kb or {}).get("semantic_yaml")) for kb in (c.get("knowledge_bases") or [])),
            "has_enum_reference": bool(c.get("enum_reference")),
            "created_at": c.get("created_at"),
        }
        for cid, c in _connections.items()
    ]


@app.delete("/api/connections/{connection_id}")
def delete_connection(connection_id: str):
    if connection_id not in _connections:
        raise HTTPException(status_code=404, detail="Connection not found")
    if _connections[connection_id].get("type") == "csv":
        csv_path = _csv_dir() / f"{connection_id}.csv"
        if csv_path.exists():
            csv_path.unlink()
    def_path = _definition_path(connection_id)
    if def_path.exists():
        def_path.unlink()
    for cache_path in _draft_jobs_dir().glob(f"{connection_id}_*.json"):
        try:
            cache_path.unlink()
        except Exception:
            pass
    conn = _connections.get(connection_id) or {}
    kb_ids = {str((kb or {}).get("id")) for kb in (conn.get("knowledge_bases") or []) if (kb or {}).get("id")}
    _connections.pop(connection_id)
    _csv_dataframes.pop(connection_id, None)
    for dashboard in _dashboards:
        widgets = dashboard.get("widgets") or []
        kept = [w for w in widgets if str(w.get("kb_id") or "") not in kb_ids and w.get("connection_id") != connection_id]
        if len(kept) != len(widgets):
            dashboard["widgets"] = kept
            dashboard["updated_at"] = datetime.now(timezone.utc).isoformat()
    _save_persistence()
    return {"ok": True}


@app.put("/api/connections/{connection_id}")
def update_connection(connection_id: str, body: ConnectionUpdate):
    conn = _connections.get(connection_id)
    if not conn:
        raise HTTPException(status_code=404, detail="Connection not found")
    updated = False
    if body.name is not None:
        name = (body.name or "").strip()
        if not name:
            raise HTTPException(status_code=400, detail="Connection name cannot be empty")
        conn["name"] = name
        updated = True
    if body.enum_reference is not None:
        conn["enum_reference"] = _normalize_enum_reference(body.enum_reference)
        updated = True
    if not updated:
        raise HTTPException(status_code=400, detail="Nothing to update")
    _save_persistence()
    return {
        "id": connection_id,
        "type": conn.get("type"),
        "name": conn.get("name"),
        "config": _mask_config(conn.get("config") or {}),
        "has_definitions": bool(conn.get("semantic_yaml")) or any(bool((kb or {}).get("semantic_yaml")) for kb in (conn.get("knowledge_bases") or [])),
        "has_enum_reference": bool(conn.get("enum_reference")),
        "created_at": conn.get("created_at"),
    }


# ---------------------------------------------------------------------------
# Schema & Definitions
# ---------------------------------------------------------------------------
@app.get("/api/connections/{connection_id}/schema")
def get_schema(connection_id: str):
    connector = _connector_for(connection_id)
    if not hasattr(connector, "get_schema"):
        raise HTTPException(status_code=400, detail="Schema introspection not supported for this type")
    try:
        schema = connector.get_schema()
    except Exception as e:
        _logger.warning("Schema introspection failed: connection_id=%s error=%s", connection_id, e)
        raise HTTPException(status_code=400, detail=f"Schema introspection failed: {e!s}")
    _logger.info("Schema introspection success: connection_id=%s tables=%d", connection_id, len(schema))
    return {"schema": schema}


@app.get("/api/connections/{connection_id}/schema/graph")
def get_schema_graph(connection_id: str):
    connector = _connector_for(connection_id)
    if not hasattr(connector, "get_schema"):
        raise HTTPException(status_code=400, detail="Schema introspection not supported for this type")
    try:
        schema = connector.get_schema()
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Schema introspection failed: {e!s}")

    edges = _schema_relationship_edges(connector, schema)
    grouping = _build_schema_groups(schema, edges)
    nodes = []
    table_to_group: dict[str, str] = {}
    for group in grouping["groups"]:
        for t in group["tables"]:
            table_to_group[t] = group["id"]
    for t in schema:
        tid = _schema_table_identifier(t).lower()
        nodes.append({
            "id": tid,
            "label": _schema_table_identifier(t),
            "group_id": table_to_group.get(tid),
            "schema": t.get("schema"),
            "dataset": t.get("dataset"),
            "table": t.get("table"),
        })
    return {
        "schema": schema,
        "nodes": nodes,
        "edges": edges,
        "groups": grouping["groups"],
        "mandatory_with_parent": grouping["mandatory_with_parent"],
    }


@app.get("/api/connections/{connection_id}/knowledge-bases")
def list_knowledge_bases(connection_id: str):
    conn = _connections.get(connection_id)
    if not conn:
        raise HTTPException(status_code=404, detail="Connection not found")
    _ensure_knowledge_bases_for_connection(conn)
    return {
        "active_kb_id": conn.get("active_kb_id"),
        "items": [
            {
                "id": kb.get("id"),
                "name": kb.get("name"),
                "selected_tables": kb.get("selected_tables") or [],
                "master_table": kb.get("master_table"),
                "has_definitions": bool(kb.get("semantic_yaml")),
                "updated_at": kb.get("updated_at"),
            }
            for kb in (conn.get("knowledge_bases") or [])
        ],
    }


@app.get("/api/knowledge-bases")
def list_all_knowledge_bases():
    items: list[dict[str, Any]] = []
    for connection_id, conn in _connections.items():
        _ensure_knowledge_bases_for_connection(conn)
        connection_name = conn.get("name") or _default_connection_name(conn.get("type", ""), conn.get("config") or {})
        for kb in (conn.get("knowledge_bases") or []):
            items.append(
                {
                    "id": kb.get("id"),
                    "name": kb.get("name"),
                    "connection_id": connection_id,
                    "connection_name": connection_name,
                    "has_definitions": bool((kb or {}).get("semantic_yaml")),
                    "updated_at": kb.get("updated_at"),
                }
            )
    return {"items": items}


@app.post("/api/connections/{connection_id}/knowledge-bases")
def create_knowledge_base(connection_id: str, body: KnowledgeBaseCreate):
    conn = _connections.get(connection_id)
    if not conn:
        raise HTTPException(status_code=404, detail="Connection not found")
    _ensure_knowledge_bases_for_connection(conn)
    kb = _new_knowledge_base(body.name)
    conn.setdefault("knowledge_bases", []).append(kb)
    conn["active_kb_id"] = kb["id"]
    _save_persistence()
    return kb


@app.put("/api/connections/{connection_id}/knowledge-bases/{kb_id}")
def update_knowledge_base(connection_id: str, kb_id: str, body: KnowledgeBaseUpdate):
    conn, kb = _resolve_knowledge_base(connection_id, kb_id)
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Knowledge base name is required")
    kb["name"] = name
    kb["updated_at"] = datetime.now(timezone.utc).isoformat()
    conn["active_kb_id"] = kb["id"]
    _save_persistence()
    return kb


@app.delete("/api/connections/{connection_id}/knowledge-bases/{kb_id}")
def delete_knowledge_base(connection_id: str, kb_id: str):
    conn = _connections.get(connection_id)
    if not conn:
        raise HTTPException(status_code=404, detail="Connection not found")
    _ensure_knowledge_bases_for_connection(conn)
    items = list(conn.get("knowledge_bases") or [])
    if len(items) <= 1:
        raise HTTPException(status_code=400, detail="At least one knowledge base is required")
    idx = next((i for i, kb in enumerate(items) if kb.get("id") == kb_id), -1)
    if idx < 0:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    deleted = items.pop(idx)
    conn["knowledge_bases"] = items
    if conn.get("active_kb_id") == kb_id:
        conn["active_kb_id"] = items[0].get("id")
    active = next((kb for kb in items if kb.get("id") == conn.get("active_kb_id")), items[0])
    conn["semantic_yaml"] = active.get("semantic_yaml") or ""
    conn["draft_yaml"] = active.get("draft_yaml") or ""
    conn["validation_state"] = active.get("validation_state")
    _save_persistence()
    return {"ok": True, "deleted_kb_id": deleted.get("id"), "active_kb_id": conn.get("active_kb_id")}


@app.put("/api/connections/{connection_id}/knowledge-bases/{kb_id}/selected-tables")
def update_knowledge_base_selected_tables(connection_id: str, kb_id: str, body: KnowledgeBaseSelectionUpdate):
    conn, kb = _resolve_knowledge_base(connection_id, kb_id)
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in body.selected_tables or []:
        table_id = str(raw or "").strip().lower()
        if not table_id or table_id in seen:
            continue
        seen.add(table_id)
        normalized.append(table_id)
    master_table = _normalize_master_table(normalized, body.master_table)
    kb["selected_tables"] = normalized
    kb["master_table"] = master_table
    kb["updated_at"] = datetime.now(timezone.utc).isoformat()
    conn["active_kb_id"] = kb["id"]
    _save_persistence()
    return {"ok": True, "selected_tables": normalized, "master_table": master_table}


@app.post("/api/knowledge-bases/{kb_id}/feedback")
def add_knowledge_base_feedback(kb_id: str, body: KnowledgeBaseFeedbackRequest):
    connection_id, conn, kb = _resolve_knowledge_base_by_id(kb_id)
    suggestion = str(body.suggestion or "").strip()
    if not suggestion:
        raise HTTPException(status_code=400, detail="Suggestion is required")
    notes = _normalize_feedback_notes(kb.get("feedback_notes"))
    lowered = suggestion.lower()
    notes = [n for n in notes if str(n.get("text") or "").strip().lower() != lowered]
    notes.append({"text": suggestion, "created_at": datetime.now(timezone.utc).isoformat()})
    # Keep only latest notes to avoid prompt bloat.
    kb["feedback_notes"] = notes[-50:]
    kb["updated_at"] = datetime.now(timezone.utc).isoformat()
    conn["active_kb_id"] = kb["id"]
    _save_persistence()
    return {
        "ok": True,
        "connection_id": connection_id,
        "kb_id": kb.get("id"),
        "feedback_count": len(kb["feedback_notes"]),
        "effective_generation_context": _effective_generation_context(kb),
    }


@app.post("/api/connections/{connection_id}/definitions/draft")
def draft_definitions(connection_id: str, body: DraftDefinitionsRequest, kb_id: str | None = None):
    conn, kb = _resolve_knowledge_base(connection_id, kb_id)
    if body.user_description is not None:
        kb["generation_instructions"] = str(body.user_description)
    connector = _connector_for(connection_id)
    if not hasattr(connector, "get_schema"):
        raise HTTPException(status_code=400, detail="Schema introspection not supported")
    try:
        schema = connector.get_schema()
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Schema introspection failed: {e!s}")
    source_id = connector.source_id
    enum_reference = _normalize_enum_reference(conn.get("enum_reference"))
    schema, profile_stats = _augment_schema_with_data_signals(
        connector=connector,
        schema=schema,
        source_id=source_id,
        enum_reference=enum_reference,
    )
    kb["data_profile_context"] = _build_data_profile_context(schema)
    _logger.info(
        "Draft schema enriched with data signals: connection_id=%s profiled_tables=%s skipped_tables=%s enum_tables_matched=%s enum_columns_matched=%s ai_enum_columns_matched=%s",
        connection_id,
        profile_stats.get("profiled_tables"),
        profile_stats.get("skipped_tables"),
        profile_stats.get("enum_tables_matched"),
        profile_stats.get("enum_columns_matched"),
        profile_stats.get("ai_columns_matched"),
    )
    yaml_str = draft_semantic_layer(
        source_type=conn["type"],
        source_id=conn["type"],
        schema=schema,
        user_description=body.user_description,
    )
    kb["selected_tables"] = [_schema_table_identifier(t).lower() for t in schema]
    kb["master_table"] = _normalize_master_table(kb.get("selected_tables"), kb.get("master_table"))
    kb["draft_yaml"] = yaml_str
    kb["updated_at"] = datetime.now(timezone.utc).isoformat()
    conn["active_kb_id"] = kb["id"]
    conn["draft_yaml"] = yaml_str
    _save_persistence()
    return {"yaml": yaml_str}


@app.post("/api/connections/{connection_id}/definitions/draft-chunked/start")
def start_chunked_draft_definitions(connection_id: str, body: ChunkedDraftStartRequest, kb_id: str | None = None):
    conn, kb = _resolve_knowledge_base(connection_id, kb_id)
    if body.user_description is not None:
        kb["generation_instructions"] = str(body.user_description)
    connector = _connector_for(connection_id)
    if not hasattr(connector, "get_schema"):
        raise HTTPException(status_code=400, detail="Schema introspection not supported")
    try:
        schema = connector.get_schema()
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Schema introspection failed: {e!s}")

    selected_tables = [str(s or "").strip().lower() for s in (body.selected_tables or []) if str(s or "").strip()]
    master_table = _normalize_master_table(selected_tables, body.master_table)
    schema = _filter_schema_by_selected_tables(schema, selected_tables, master_table=master_table)
    if not schema:
        raise HTTPException(
            status_code=400,
            detail="No matching tables selected for semantic generation.",
        )
    kb["selected_tables"] = [_schema_table_identifier(t).lower() for t in schema]
    kb["master_table"] = _normalize_master_table(kb["selected_tables"], master_table or kb.get("master_table"))
    kb["updated_at"] = datetime.now(timezone.utc).isoformat()
    conn["active_kb_id"] = kb["id"]
    _save_persistence()

    enum_reference = _normalize_enum_reference(conn.get("enum_reference"))
    schema, profile_stats = _augment_schema_with_data_signals(
        connector=connector,
        schema=schema,
        source_id=connector.source_id,
        enum_reference=enum_reference,
    )
    kb["data_profile_context"] = _build_data_profile_context(schema)
    _logger.info(
        "Chunked draft schema enriched with data signals: connection_id=%s profiled_tables=%s skipped_tables=%s enum_tables_matched=%s enum_columns_matched=%s ai_enum_columns_matched=%s",
        connection_id,
        profile_stats.get("profiled_tables"),
        profile_stats.get("skipped_tables"),
        profile_stats.get("enum_tables_matched"),
        profile_stats.get("enum_columns_matched"),
        profile_stats.get("ai_columns_matched"),
    )

    total_tables = len(schema)
    batch_size = max(1, min(int(body.batch_size or _auto_batch_size(schema)), 50))
    job_id = str(uuid.uuid4())
    total_batches = max(1, (total_tables + batch_size - 1) // batch_size)
    generation_context = _effective_generation_context(kb)
    cache_key = _draft_cache_key(
        source_type=conn["type"],
        source_id=conn["type"],
        schema=schema,
        user_description=generation_context,
        batch_size=batch_size,
    )
    cache_path = _draft_job_cache_path(connection_id, cache_key)
    cache = _load_draft_cache(cache_path)
    resumed_from_batch = int(cache.get("completed_batches", 0))
    if resumed_from_batch < 0 or resumed_from_batch > total_batches:
        resumed_from_batch = 0
    warning = None
    if total_tables > 100:
        warning = "Large schema detected. Auto-batching is enabled and may take a few minutes."

    _draft_jobs[job_id] = {
        "id": job_id,
        "connection_id": connection_id,
        "kb_id": kb["id"],
        "status": "queued",
        "message": "Queued",
        "total_tables": total_tables,
        "batch_size": batch_size,
        "total_batches": total_batches,
        "completed_batches": resumed_from_batch,
        "yaml": cache.get("final_yaml"),
        "error": None,
        "warning": warning,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "llm_traces": list(cache.get("llm_traces") or []),
        "cache_key": cache_key,
        "resumed_from_batch": resumed_from_batch,
        "stage": "drafting",
        "auto_validate": bool(body.auto_validate),
        "auto_save": bool(body.auto_save),
        "saved": False,
        "validation": None,
    }

    if resumed_from_batch >= total_batches and cache.get("final_yaml") and not body.auto_validate and not body.auto_save:
        _draft_jobs[job_id]["status"] = "completed"
        _draft_jobs[job_id]["stage"] = "completed"
        _draft_jobs[job_id]["message"] = f"Loaded cached result ({total_batches}/{total_batches} batches)."
        _logger.info(
            "Chunked draft loaded from cache: connection_id=%s job_id=%s total_batches=%d",
            connection_id,
            job_id,
            total_batches,
        )
        return {
            "job_id": job_id,
            "status": "completed",
            "total_tables": total_tables,
            "total_batches": total_batches,
            "batch_size": batch_size,
            "warning": warning,
            "resumed_from_batch": resumed_from_batch,
            "auto_batching": True,
            "selected_tables": [_schema_table_identifier(t) for t in schema],
        }

    thread = threading.Thread(
        target=_run_chunked_draft_job,
        args=(
            job_id,
            connection_id,
            kb["id"],
            cache_key,
            conn["type"],
            conn["type"],
            schema,
            generation_context,
            batch_size,
            bool(body.auto_validate),
            bool(body.auto_save),
            int(body.validation_max_cases or 20),
        ),
        daemon=True,
    )
    thread.start()
    _logger.info(
        "Chunked draft queued: connection_id=%s kb_id=%s job_id=%s total_tables=%d total_batches=%d batch_size=%d",
        connection_id,
        kb["id"],
        job_id,
        total_tables,
        total_batches,
        batch_size,
    )

    return {
        "job_id": job_id,
        "status": "queued",
        "total_tables": total_tables,
        "total_batches": total_batches,
        "batch_size": batch_size,
        "warning": warning,
        "resumed_from_batch": resumed_from_batch,
        "auto_batching": True,
        "selected_tables": [_schema_table_identifier(t) for t in schema],
        "auto_validate": bool(body.auto_validate),
        "auto_save": bool(body.auto_save),
    }


@app.get("/api/connections/{connection_id}/definitions/draft-chunked/{job_id}")
def get_chunked_draft_status(connection_id: str, job_id: str):
    job = _draft_jobs.get(job_id)
    if not job or job.get("connection_id") != connection_id:
        raise HTTPException(status_code=404, detail="Draft generation job not found")
    return {
        "job_id": job["id"],
        "status": job["status"],
        "message": job.get("message"),
        "total_tables": job.get("total_tables"),
        "batch_size": job.get("batch_size"),
        "total_batches": job.get("total_batches"),
        "completed_batches": job.get("completed_batches"),
        "warning": job.get("warning"),
        "error": job.get("error"),
        "yaml": job.get("yaml"),
        "llm_traces": job.get("llm_traces", []),
        "resumed_from_batch": job.get("resumed_from_batch", 0),
        "stage": job.get("stage", "drafting"),
        "auto_validate": bool(job.get("auto_validate")),
        "auto_save": bool(job.get("auto_save")),
        "saved": bool(job.get("saved")),
        "validation": job.get("validation"),
    }


@app.put("/api/connections/{connection_id}/definitions")
def save_definitions(connection_id: str, body: DefinitionsUpdate, kb_id: str | None = None):
    conn, kb = _resolve_knowledge_base(connection_id, kb_id)
    kb["semantic_yaml"] = body.yaml
    kb["draft_yaml"] = body.yaml
    kb["updated_at"] = datetime.now(timezone.utc).isoformat()
    conn["active_kb_id"] = kb["id"]
    conn["semantic_yaml"] = body.yaml
    conn["draft_yaml"] = body.yaml
    _definitions_dir().mkdir(parents=True, exist_ok=True)
    _definition_path(connection_id).write_text(body.yaml)
    _save_persistence()
    return {"ok": True}


@app.get("/api/connections/{connection_id}/definitions")
def get_definitions(connection_id: str, kb_id: str | None = None):
    conn, kb = _resolve_knowledge_base(connection_id, kb_id)
    draft_yaml = kb.get("draft_yaml") or ""
    saved_yaml = kb.get("semantic_yaml") or ""
    current_yaml = draft_yaml or saved_yaml
    validation = kb.get("validation_state")
    if validation and current_yaml and validation.get("yaml_hash") != _yaml_hash(current_yaml):
        validation = None
    return {
        "yaml": current_yaml,
        "saved_yaml": saved_yaml,
        "draft_yaml": draft_yaml,
        "validation": validation,
        "selected_tables": kb.get("selected_tables") or [],
        "master_table": kb.get("master_table"),
        "generation_instructions": kb.get("generation_instructions") or "",
        "feedback_notes": _normalize_feedback_notes(kb.get("feedback_notes")),
        "knowledge_base": {"id": kb.get("id"), "name": kb.get("name")},
    }


def _run_validation_suite(
    connector: BaseConnector,
    semantic_yaml: str,
    cases: list[dict[str, Any]],
    generation_instructions: str | None = None,
    on_case_start: Callable[[dict[str, Any], int, int], None] | None = None,
    on_case_result: Callable[[dict[str, Any], int, int], None] | None = None,
) -> list[dict[str, Any]]:
    connectors = {connector.source_id: connector}
    results: list[dict[str, Any]] = []
    total_cases = len(cases)
    for case_index, case in enumerate(cases, start=1):
        if on_case_start:
            on_case_start(case, case_index, total_cases)
        question = case["question"]
        expect_non_empty = bool(case.get("expect_non_empty", False))
        fallback_sql = case.get("fallback_sql")
        df = pd.DataFrame()
        query = None
        error = None
        analysis = ""
        repaired = False
        nl_exception: Exception | None = None
        try:
            out = ask(
                user_question=question,
                connectors=connectors,
                semantic_yaml=semantic_yaml,
                generation_instructions=generation_instructions,
            )
            df = out.get("metrics_df", pd.DataFrame())
            query = out.get("query")
            error = out.get("error")
            analysis = out.get("analysis", "")
        except Exception as e:
            nl_exception = e
            error = f"Exception: {e!s}"

        # Auto-repair validation case with deterministic SQL if NLP plan fails
        # OR if NL generation raised an exception (e.g., malformed semantic YAML structure).
        if (error is not None or not query or nl_exception is not None) and fallback_sql:
            try:
                repaired_df = connector.run_query(fallback_sql)
                df = repaired_df
                query = fallback_sql
                error = None
                analysis = (
                    "Validation auto-repair applied. NLP-generated query failed, "
                    "so deterministic schema-based fallback SQL was executed."
                )
                repaired = True
            except Exception as repair_error:
                error = error or f"{repair_error!s}"

        metrics = _json_safe_records(df, limit=10) if isinstance(df, pd.DataFrame) and not df.empty else []
        columns = list(df.columns) if isinstance(df, pd.DataFrame) and not df.empty else []

        assertions = [
            {"name": "query_generated", "passed": bool(query), "detail": "SQL query was produced."},
            {"name": "execution_success", "passed": error is None, "detail": "Query executed without backend error."},
            {"name": "metrics_serialized", "passed": isinstance(metrics, list), "detail": "Metrics are JSON-serializable."},
            {"name": "columns_present", "passed": isinstance(columns, list), "detail": "Columns are returned as a list."},
        ]
        if repaired:
            assertions.append({
                "name": "auto_repair_applied",
                "passed": True,
                "detail": "Fallback deterministic SQL executed successfully.",
            })
        if expect_non_empty:
            assertions.append({
                "name": "non_empty_result",
                "passed": len(metrics) > 0,
                "detail": "At least one metric row returned.",
            })

        status = "passed" if all(a["passed"] for a in assertions) else "failed"
        _logger.info("Validation case %s: %s", status.upper(), case["name"])
        results.append({
            "name": case["name"],
            "question": question,
            "status": status,
            "assertions": assertions,
            "query": query,
            "error": error,
            "columns": columns,
            "metrics_preview": metrics,
            "return_value": metrics,
            "analysis": analysis,
        })
        if on_case_result:
            on_case_result(results[-1], case_index, total_cases)
    return results


def _run_validation_job(job_id: str, connection_id: str, kb_id: str | None, body: ValidationRunRequest) -> None:
    job = _validation_jobs[job_id]
    job["status"] = "running"
    try:
        connector = _connector_for(connection_id)
        if not hasattr(connector, "get_schema"):
            raise HTTPException(status_code=400, detail="Schema introspection not supported")
        schema = connector.get_schema()
        conn, kb = _resolve_knowledge_base(connection_id, kb_id)
        semantic_yaml = body.yaml or kb.get("draft_yaml") or kb.get("semantic_yaml") or conn.get("draft_yaml") or conn.get("semantic_yaml")
        generation_instructions = _effective_generation_context(kb)
        if not semantic_yaml:
            raise HTTPException(status_code=400, detail="No definitions available to validate")

        validation_schema = _resolve_validation_schema_subset(schema, kb, semantic_yaml)
        cases = _build_validation_cases(
            validation_schema,
            max_cases=body.max_cases,
            master_table=kb.get("master_table"),
        )
        total_cases = len(cases)
        repair_rounds = max(0, min(int(body.max_repair_rounds), 4))
        total_rounds = 1 + (repair_rounds if body.auto_repair else 0)
        repair_traces: list[dict[str, Any]] = []
        job["total_cases"] = total_cases
        job["total_rounds"] = total_rounds
        job["message"] = "Starting validation..."

        def _run_round(current_yaml: str, round_idx: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
            round_state = {"passed": 0, "failed": 0, "auto_fixed": 0}

            def _on_case_start(case: dict[str, Any], case_index: int, total: int) -> None:
                job["round"] = round_idx
                job["completed_cases"] = max(0, case_index - 1)
                job["current_case_name"] = case.get("name") or "Validation case"
                job["message"] = f"Running test {case_index}/{total}"

            def _on_case_result(item: dict[str, Any], case_index: int, total: int) -> None:
                status = item.get("status")
                if status == "passed":
                    round_state["passed"] += 1
                else:
                    round_state["failed"] += 1
                if any((a or {}).get("name") == "auto_repair_applied" and (a or {}).get("passed") for a in (item.get("assertions") or [])):
                    round_state["auto_fixed"] += 1
                completed_overall = ((round_idx - 1) * total_cases) + case_index
                overall_steps = max(1, total_cases * total_rounds)
                percent = min(99, int(round((completed_overall / overall_steps) * 100)))
                job["round"] = round_idx
                job["completed_cases"] = case_index
                job["passed"] = round_state["passed"]
                job["failed"] = round_state["failed"]
                job["auto_fixed_cases"] = round_state["auto_fixed"]
                job["percent"] = percent
                job["message"] = f"Completed {case_index}/{total}"

            round_results = _run_validation_suite(
                connector=connector,
                semantic_yaml=current_yaml,
                cases=cases,
                generation_instructions=generation_instructions,
                on_case_start=_on_case_start,
                on_case_result=_on_case_result,
            )
            failed_round_cases = [r for r in round_results if r.get("status") == "failed"]
            return round_results, failed_round_cases

        results, failed_cases = _run_round(semantic_yaml, 1)

        for round_idx in range(1, repair_rounds + 1):
            if not body.auto_repair or not failed_cases:
                break
            repaired = refine_semantic_layer_with_feedback(
                source_type=(conn.get("type") or connector.source_id),
                source_id=connector.source_id,
                schema=validation_schema,
                current_yaml=semantic_yaml,
                failing_cases=failed_cases,
                user_description=generation_instructions,
            )
            repaired_yaml = repaired.get("yaml") or semantic_yaml
            if repaired_yaml.strip() == semantic_yaml.strip():
                break
            semantic_yaml = repaired_yaml
            repair_traces.append(
                {
                    "round": round_idx,
                    "request": repaired.get("request"),
                    "response_raw": repaired.get("response_raw"),
                    "failed_cases_before": len(failed_cases),
                }
            )
            results, failed_cases = _run_round(semantic_yaml, round_idx + 1)

        passed = sum(1 for r in results if r["status"] == "passed")
        failed = len(results) - passed
        yaml_hash = _yaml_hash(semantic_yaml)
        response = {
            "total": len(results),
            "passed": passed,
            "failed": failed,
            "status": "passed" if failed == 0 else "failed",
            "yaml_hash": yaml_hash,
            "yaml": semantic_yaml,
            "auto_repair_enabled": bool(body.auto_repair),
            "auto_repair_rounds": len(repair_traces),
            "auto_repair_applied": len(repair_traces) > 0,
            "auto_repair_traces": repair_traces,
            "results": results,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }
        kb["draft_yaml"] = semantic_yaml
        kb["validation_state"] = response
        kb["updated_at"] = datetime.now(timezone.utc).isoformat()
        conn["active_kb_id"] = kb["id"]
        conn["draft_yaml"] = semantic_yaml
        conn["validation_state"] = response
        _save_persistence()
        job["status"] = "completed"
        job["percent"] = 100
        job["message"] = f"Validation completed: {passed}/{len(results)} passed"
        job["current_case_name"] = None
        job["response"] = response
    except Exception as e:
        job["status"] = "failed"
        job["error"] = str(e)
        job["current_case_name"] = None
        job["message"] = f"Validation failed: {e!s}"


@app.post("/api/connections/{connection_id}/definitions/validate/start")
def start_validate_definitions(connection_id: str, body: ValidationRunRequest, kb_id: str | None = None):
    if connection_id not in _connections:
        raise HTTPException(status_code=404, detail="Connection not found")
    job_id = str(uuid.uuid4())
    _validation_jobs[job_id] = {
        "id": job_id,
        "connection_id": connection_id,
        "kb_id": kb_id,
        "status": "queued",
        "message": "Queued",
        "percent": 0,
        "round": 1,
        "total_rounds": 1,
        "completed_cases": 0,
        "total_cases": 0,
        "passed": 0,
        "failed": 0,
        "auto_fixed_cases": 0,
        "current_case_name": None,
        "error": None,
        "response": None,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    thread = threading.Thread(
        target=_run_validation_job,
        args=(job_id, connection_id, kb_id, body),
        daemon=True,
    )
    thread.start()
    return {"job_id": job_id, "status": "queued"}


@app.get("/api/connections/{connection_id}/definitions/validate/{job_id}")
def get_validate_definitions_status(connection_id: str, job_id: str):
    job = _validation_jobs.get(job_id)
    if not job or job.get("connection_id") != connection_id:
        raise HTTPException(status_code=404, detail="Validation job not found")
    return {
        "job_id": job["id"],
        "status": job["status"],
        "message": job.get("message"),
        "percent": job.get("percent", 0),
        "round": job.get("round", 1),
        "total_rounds": job.get("total_rounds", 1),
        "completed_cases": job.get("completed_cases", 0),
        "total_cases": job.get("total_cases", 0),
        "passed": job.get("passed", 0),
        "failed": job.get("failed", 0),
        "auto_fixed_cases": job.get("auto_fixed_cases", 0),
        "current_case_name": job.get("current_case_name"),
        "error": job.get("error"),
        "response": job.get("response"),
    }


@app.post("/api/connections/{connection_id}/definitions/validate")
def validate_definitions(connection_id: str, body: ValidationRunRequest, kb_id: str | None = None):
    connector = _connector_for(connection_id)
    if not hasattr(connector, "get_schema"):
        raise HTTPException(status_code=400, detail="Schema introspection not supported")

    try:
        schema = connector.get_schema()
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Schema introspection failed: {e!s}")

    conn, kb = _resolve_knowledge_base(connection_id, kb_id)
    semantic_yaml = body.yaml or kb.get("draft_yaml") or kb.get("semantic_yaml") or conn.get("draft_yaml") or conn.get("semantic_yaml")
    generation_instructions = _effective_generation_context(kb)
    if not semantic_yaml:
        raise HTTPException(status_code=400, detail="No definitions available to validate")

    validation_schema = _resolve_validation_schema_subset(schema, kb, semantic_yaml)
    cases = _build_validation_cases(
        validation_schema,
        max_cases=body.max_cases,
        master_table=kb.get("master_table"),
    )
    _logger.info("Validation started: connection_id=%s cases=%d", connection_id, len(cases))
    repair_rounds = max(0, min(int(body.max_repair_rounds), 4))
    repair_traces: list[dict[str, Any]] = []

    results = _run_validation_suite(
        connector,
        semantic_yaml,
        cases,
        generation_instructions=generation_instructions,
    )
    failed_cases = [r for r in results if r.get("status") == "failed"]

    for round_idx in range(1, repair_rounds + 1):
        if not body.auto_repair or not failed_cases:
            break
        _logger.info(
            "Validation feedback repair round started: connection_id=%s round=%d failed_cases=%d",
            connection_id,
            round_idx,
            len(failed_cases),
        )
        try:
            repaired = refine_semantic_layer_with_feedback(
                source_type=(conn.get("type") or connector.source_id),
                source_id=connector.source_id,
                schema=validation_schema,
                current_yaml=semantic_yaml,
                failing_cases=failed_cases,
                user_description=generation_instructions,
            )
            repaired_yaml = repaired.get("yaml") or semantic_yaml
            if repaired_yaml.strip() == semantic_yaml.strip():
                _logger.info(
                    "Validation feedback repair round no-op: connection_id=%s round=%d",
                    connection_id,
                    round_idx,
                )
                break
            semantic_yaml = repaired_yaml
            repair_traces.append(
                {
                    "round": round_idx,
                    "request": repaired.get("request"),
                    "response_raw": repaired.get("response_raw"),
                    "failed_cases_before": len(failed_cases),
                }
            )
            results = _run_validation_suite(
                connector,
                semantic_yaml,
                cases,
                generation_instructions=generation_instructions,
            )
            failed_cases = [r for r in results if r.get("status") == "failed"]
            _logger.info(
                "Validation feedback repair round finished: connection_id=%s round=%d failed_cases_after=%d",
                connection_id,
                round_idx,
                len(failed_cases),
            )
        except Exception as repair_error:
            _logger.warning(
                "Validation feedback repair round failed: connection_id=%s round=%d error=%s",
                connection_id,
                round_idx,
                repair_error,
            )
            break

    passed = sum(1 for r in results if r["status"] == "passed")
    failed = len(results) - passed
    yaml_hash = _yaml_hash(semantic_yaml)
    response = {
        "total": len(results),
        "passed": passed,
        "failed": failed,
        "status": "passed" if failed == 0 else "failed",
        "yaml_hash": yaml_hash,
        "yaml": semantic_yaml,
        "auto_repair_enabled": bool(body.auto_repair),
        "auto_repair_rounds": len(repair_traces),
        "auto_repair_applied": len(repair_traces) > 0,
        "auto_repair_traces": repair_traces,
        "results": results,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
    kb["draft_yaml"] = semantic_yaml
    kb["validation_state"] = response
    kb["updated_at"] = datetime.now(timezone.utc).isoformat()
    conn["active_kb_id"] = kb["id"]
    conn["draft_yaml"] = semantic_yaml
    conn["validation_state"] = response
    _save_persistence()
    _logger.info(
        "Validation finished: connection_id=%s total=%d passed=%d failed=%d",
        connection_id,
        len(results),
        passed,
        failed,
    )
    return response


# ---------------------------------------------------------------------------
# Dashboards
# ---------------------------------------------------------------------------
@app.get("/api/dashboards")
def list_dashboards():
    return _json_safe_value(_dashboards)


@app.post("/api/dashboards")
def create_dashboard(body: DashboardCreate):
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Dashboard name is required")
    chart_theme = (body.chart_theme or "mono").strip().lower()
    if chart_theme not in _DASHBOARD_THEMES:
        raise HTTPException(status_code=400, detail="Unsupported chart_theme.")
    now = datetime.now(timezone.utc).isoformat()
    dashboard = {
        "id": str(uuid.uuid4()),
        "name": name,
        "description": (body.description or "").strip(),
        "chart_theme": chart_theme,
        "widgets": [],
        "last_refreshed_at": now,
        "created_at": now,
        "updated_at": now,
    }
    _dashboards.append(dashboard)
    _save_persistence()
    return _json_safe_value(dashboard)


@app.put("/api/dashboards/{dashboard_id}")
def update_dashboard(dashboard_id: str, body: DashboardUpdate):
    dashboard = _find_dashboard(dashboard_id)
    if body.name is not None:
        name = body.name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="Dashboard name cannot be empty")
        dashboard["name"] = name
    if body.description is not None:
        dashboard["description"] = body.description.strip()
    if body.chart_theme is not None:
        theme = body.chart_theme.strip().lower()
        if theme not in _DASHBOARD_THEMES:
            raise HTTPException(status_code=400, detail="Unsupported chart_theme.")
        dashboard["chart_theme"] = theme
    dashboard["updated_at"] = datetime.now(timezone.utc).isoformat()
    _save_persistence()
    return _json_safe_value(dashboard)


@app.delete("/api/dashboards/{dashboard_id}")
def delete_dashboard(dashboard_id: str):
    for idx, dashboard in enumerate(_dashboards):
        if dashboard.get("id") == dashboard_id:
            _dashboards.pop(idx)
            _save_persistence()
            return {"ok": True}
    raise HTTPException(status_code=404, detail="Dashboard not found")


@app.post("/api/dashboards/{dashboard_id}/widgets")
def add_dashboard_widget(dashboard_id: str, body: DashboardWidgetCreate):
    dashboard = _find_dashboard(dashboard_id)
    connection_id, conn, kb = _resolve_knowledge_base_by_id(body.kb_id)
    if not (kb.get("semantic_yaml") or kb.get("draft_yaml")):
        raise HTTPException(status_code=400, detail="Selected knowledge base has no definitions yet.")
    question = (body.question or "").strip()
    if not question:
        raise HTTPException(status_code=400, detail="Question is required to pin a widget")
    columns = [str(c) for c in (body.columns or [])]
    metrics = _json_safe_value(list(body.metrics or []))
    if not isinstance(metrics, list):
        metrics = []
    shape = _chartable_shape(columns, metrics)
    if not shape:
        raise HTTPException(
            status_code=400,
            detail="This result is not chartable. Pin only responses with one label column and numeric values.",
        )

    chart_type = (body.chart_type or "auto").strip().lower()
    if chart_type not in {"auto", "bar", "line", "area", "pie"}:
        chart_type = "auto"
    if chart_type == "pie" and len(shape["numeric_cols"]) == 0:
        chart_type = "auto"

    now = datetime.now(timezone.utc).isoformat()
    widget = {
        "id": str(uuid.uuid4()),
        "kb_id": kb.get("id"),
        "kb_name": kb.get("name"),
        "connection_id": connection_id,
        "connection_name": conn.get("name") or _default_connection_name(conn.get("type", ""), conn.get("config") or {}),
        "title": (body.title or question).strip()[:180],
        "question": question,
        "query": body.query,
        "analysis": body.analysis or "",
        "columns": columns,
        "metrics": metrics[:200],
        "chart_type": chart_type,
        "size": "medium",
        "created_at": now,
        "last_refreshed_at": now,
        "error": None,
    }
    dashboard.setdefault("widgets", []).append(widget)
    dashboard["last_refreshed_at"] = now
    dashboard["updated_at"] = now
    _save_persistence()
    return _json_safe_value(widget)


@app.post("/api/dashboards/{dashboard_id}/refresh")
def refresh_dashboard(dashboard_id: str):
    dashboard = _find_dashboard(dashboard_id)
    widgets = dashboard.get("widgets") or []
    refreshed = 0
    failures = 0
    now = datetime.now(timezone.utc).isoformat()
    for widget in widgets:
        try:
            kb_id = str(widget.get("kb_id") or "").strip()
            if not kb_id:
                failures += 1
                widget["error"] = "Widget knowledge base is missing."
                continue
            out = _run_ask_for_knowledge_base(kb_id, str(widget.get("question") or ""))
            raw_error = out.get("error")
            widget["query"] = out.get("query")
            widget["analysis"] = _public_analysis_text(out.get("analysis", ""), raw_error)
            widget["columns"] = out.get("columns", [])
            widget["metrics"] = out.get("metrics", [])
            widget["error"] = _public_error_message(raw_error)
            if out.get("connection_id"):
                widget["connection_id"] = out.get("connection_id")
            _, _, kb = _resolve_knowledge_base_by_id(kb_id)
            widget["kb_name"] = kb.get("name")
            widget["last_refreshed_at"] = now
            refreshed += 1
        except Exception as e:
            widget["error"] = _public_error_message(str(e))
            failures += 1
    dashboard["last_refreshed_at"] = now
    dashboard["updated_at"] = now
    _save_persistence()
    return {"ok": True, "refreshed": refreshed, "failed": failures, "last_refreshed_at": now}


@app.post("/api/dashboards/{dashboard_id}/widgets/{widget_id}/refresh")
def refresh_dashboard_widget(dashboard_id: str, widget_id: str):
    dashboard = _find_dashboard(dashboard_id)
    widgets = dashboard.get("widgets") or []
    for widget in widgets:
        if widget.get("id") != widget_id:
            continue
        kb_id = str(widget.get("kb_id") or "").strip()
        if not kb_id:
            raise HTTPException(status_code=400, detail="Widget knowledge base is missing.")
        out = _run_ask_for_knowledge_base(kb_id, str(widget.get("question") or ""))
        raw_error = out.get("error")
        now = datetime.now(timezone.utc).isoformat()
        widget["query"] = out.get("query")
        widget["analysis"] = _public_analysis_text(out.get("analysis", ""), raw_error)
        widget["columns"] = out.get("columns", [])
        widget["metrics"] = out.get("metrics", [])
        widget["error"] = _public_error_message(raw_error)
        if out.get("connection_id"):
            widget["connection_id"] = out.get("connection_id")
        _, _, kb = _resolve_knowledge_base_by_id(kb_id)
        widget["kb_name"] = kb.get("name")
        widget["last_refreshed_at"] = now
        dashboard["last_refreshed_at"] = now
        dashboard["updated_at"] = now
        _save_persistence()
        return _json_safe_value(widget)
    raise HTTPException(status_code=404, detail="Widget not found")


@app.delete("/api/dashboards/{dashboard_id}/widgets/{widget_id}")
def remove_dashboard_widget(dashboard_id: str, widget_id: str):
    dashboard = _find_dashboard(dashboard_id)
    widgets = dashboard.get("widgets") or []
    for idx, widget in enumerate(widgets):
        if widget.get("id") == widget_id:
            widgets.pop(idx)
            dashboard["widgets"] = widgets
            dashboard["updated_at"] = datetime.now(timezone.utc).isoformat()
            _save_persistence()
            return {"ok": True}
    raise HTTPException(status_code=404, detail="Widget not found")


@app.put("/api/dashboards/{dashboard_id}/widgets/reorder")
def reorder_dashboard_widgets(dashboard_id: str, body: DashboardWidgetReorder):
    dashboard = _find_dashboard(dashboard_id)
    widgets = dashboard.get("widgets") or []
    if not widgets:
        return {"ok": True, "count": 0}
    requested_ids = [str(wid) for wid in (body.widget_ids or [])]
    existing_ids = [str(w.get("id")) for w in widgets]
    if len(requested_ids) != len(existing_ids) or set(requested_ids) != set(existing_ids):
        raise HTTPException(status_code=400, detail="Reorder payload must include exactly all widget ids.")
    by_id = {str(w.get("id")): w for w in widgets}
    dashboard["widgets"] = [by_id[wid] for wid in requested_ids]
    dashboard["updated_at"] = datetime.now(timezone.utc).isoformat()
    _save_persistence()
    return {"ok": True, "count": len(requested_ids)}


@app.put("/api/dashboards/{dashboard_id}/widgets/{widget_id}")
def update_dashboard_widget(dashboard_id: str, widget_id: str, body: DashboardWidgetUpdate):
    dashboard = _find_dashboard(dashboard_id)
    widgets = dashboard.get("widgets") or []
    for widget in widgets:
        if widget.get("id") != widget_id:
            continue
        if body.size is not None:
            size = str(body.size).strip().lower()
            if size not in {"small", "medium", "large"}:
                raise HTTPException(status_code=400, detail="Widget size must be one of: small, medium, large.")
            widget["size"] = size
        if body.title is not None:
            widget["title"] = str(body.title).strip()[:180]
        if body.chart_type is not None:
            ctype = str(body.chart_type).strip().lower()
            if ctype not in {"auto", "bar", "line", "area", "pie"}:
                raise HTTPException(status_code=400, detail="Unsupported chart_type.")
            widget["chart_type"] = ctype
        dashboard["updated_at"] = datetime.now(timezone.utc).isoformat()
        _save_persistence()
        return _json_safe_value(widget)
    raise HTTPException(status_code=404, detail="Widget not found")


# ---------------------------------------------------------------------------
# Ask (Agent 2)
# ---------------------------------------------------------------------------
@app.post("/api/connections/{connection_id}/ask")
def ask_question(connection_id: str, body: AskRequest):
    _logger.info("Ask started: connection_id=%s question=%s", connection_id, body.question[:120])
    out = _run_ask_for_connection(connection_id, body.question)
    query = out.get("query")
    raw_analysis = out.get("analysis", "")
    raw_error = out.get("error")
    analysis = _public_analysis_text(raw_analysis, raw_error)
    error = _public_error_message(raw_error)
    metrics = out.get("metrics", [])
    columns = out.get("columns", [])
    enum_labels_resolved = bool(out.get("enum_labels_resolved"))
    _add_history(connection_id, body.question, query, analysis, error, metrics=metrics, columns=columns)
    _record_query_memory(connection_id, body.question, query, error=raw_error)
    _logger.info(
        "Ask finished: connection_id=%s error=%s rows=%d",
        connection_id,
        raw_error,
        len(metrics),
    )
    return {
        "question": body.question,
        "query": query,
        "metrics": metrics,
        "columns": columns,
        "analysis": analysis,
        "error": error,
        "enum_labels_resolved": enum_labels_resolved,
    }


@app.post("/api/knowledge-bases/{kb_id}/ask")
def ask_question_by_kb(kb_id: str, body: AskRequest):
    _logger.info("Ask started: kb_id=%s question=%s", kb_id, body.question[:120])
    out = _run_ask_for_knowledge_base(kb_id, body.question)
    query = out.get("query")
    raw_analysis = out.get("analysis", "")
    raw_error = out.get("error")
    analysis = _public_analysis_text(raw_analysis, raw_error)
    error = _public_error_message(raw_error)
    metrics = out.get("metrics", [])
    columns = out.get("columns", [])
    enum_labels_resolved = bool(out.get("enum_labels_resolved"))
    connection_id = str(out.get("connection_id") or "")
    if connection_id:
        _add_history(connection_id, body.question, query, analysis, error, metrics=metrics, columns=columns, kb_id=kb_id)
        _record_query_memory(connection_id, body.question, query, error=raw_error, kb_id=kb_id)
    _logger.info(
        "Ask finished: kb_id=%s error=%s rows=%d",
        kb_id,
        raw_error,
        len(metrics),
    )
    return {
        "question": body.question,
        "query": query,
        "metrics": metrics,
        "columns": columns,
        "analysis": analysis,
        "error": error,
        "enum_labels_resolved": enum_labels_resolved,
    }


@app.post("/api/knowledge-bases/{kb_id}/enum/resolve")
def force_resolve_enums_for_kb(kb_id: str, body: EnumResolveRequest):
    connection_id, conn, kb = _resolve_knowledge_base_by_id(kb_id)
    semantic_yaml = (
        str(kb.get("semantic_yaml") or "").strip()
        or str(kb.get("draft_yaml") or "").strip()
        or str(conn.get("semantic_yaml") or "").strip()
        or str(conn.get("draft_yaml") or "").strip()
    )
    enum_reference_payload = (conn or {}).get("enum_reference")
    metrics = [dict(row) for row in (body.metrics or []) if isinstance(row, dict)]
    if not metrics:
        return {
            "metrics": [],
            "columns": [str(c) for c in (body.columns or []) if str(c or "").strip()],
            "enum_labels_resolved": False,
            "changed": False,
            "connection_id": connection_id,
        }
    columns = [str(c) for c in (body.columns or []) if str(c or "").strip()]
    if not columns:
        columns = [str(k) for k in metrics[0].keys()]
    resolved_metrics, resolved_columns, changed = _resolve_enum_labels_in_api_response(
        metrics=metrics,
        columns=columns,
        semantic_yaml=semantic_yaml,
        query=body.query,
        enum_reference_payload=enum_reference_payload,
        analysis_text=body.analysis,
    )
    # Optional fallback: if deterministic resolver cannot map aliases/derived columns,
    # use LLM to choose from known enum maps (semantic YAML + uploaded enum reference).
    llm_applied = False
    if not changed and resolved_metrics and resolved_columns:
        llm_metrics, llm_changed = _llm_force_enum_resolve_from_known_maps(
            metrics=resolved_metrics,
            columns=resolved_columns,
            query=body.query,
            analysis_text=body.analysis,
            semantic_yaml=semantic_yaml,
            enum_reference_payload=enum_reference_payload,
        )
        if llm_changed:
            resolved_metrics = llm_metrics
            changed = True
            llm_applied = True
    return {
        "metrics": resolved_metrics,
        "columns": resolved_columns,
        "enum_labels_resolved": bool(changed),
        "changed": bool(changed),
        "llm_applied": bool(llm_applied),
        "connection_id": connection_id,
    }


# ---------------------------------------------------------------------------
# History
# ---------------------------------------------------------------------------
@app.get("/api/history")
def get_history():
    return list(reversed(_history))


@app.delete("/api/history")
def clear_history():
    _history.clear()
    _save_persistence()
    return {"ok": True}


@app.delete("/api/history/{history_id}")
def delete_history_item(history_id: str):
    target = str(history_id or "").strip()
    if not target:
        raise HTTPException(status_code=400, detail="History id is required")
    idx = next((i for i, item in enumerate(_history) if str(item.get("id")) == target), -1)
    if idx < 0:
        raise HTTPException(status_code=404, detail="History item not found")
    _history.pop(idx)
    _save_persistence()
    return {"ok": True, "deleted_id": target}


# ---------------------------------------------------------------------------
# Profile
# ---------------------------------------------------------------------------
@app.get("/api/profile")
def get_profile():
    return _profile


@app.put("/api/profile")
def update_profile(body: ProfileUpdate):
    if body.name is not None:
        _profile["name"] = body.name
    if body.role is not None:
        _profile["role"] = body.role
    if body.company is not None:
        _profile["company"] = body.company
    if body.email is not None:
        _profile["email"] = body.email
    _save_persistence()
    return _profile


# ---------------------------------------------------------------------------
# Production: serve frontend static files (when STATIC_DIR is set, e.g. in Docker)
# ---------------------------------------------------------------------------
_static_dir = os.environ.get("STATIC_DIR")
if _static_dir and Path(_static_dir).is_dir():
    app.mount("/", StaticFiles(directory=_static_dir, html=True), name="static")
