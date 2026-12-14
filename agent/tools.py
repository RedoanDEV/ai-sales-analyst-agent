"""Tools the agent can call: inspect the schema, run read-only SQL, and draw charts.

Every tool returns a JSON string for the model. Charts are also kept on the
`ToolBox` instance so the UI can render them next to the answer.
"""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd
import plotly.express as px

MAX_ROWS = 200          # rows returned to the model per query
QUERY_TIMEOUT_S = 10    # abort runaway queries

_WRITE_WORDS = re.compile(
    r"\b(insert|update|delete|drop|alter|create|replace|attach|detach|pragma|vacuum|reindex)\b",
    re.IGNORECASE,
)

# JSON-schema tool definitions sent to Claude (strict: inputs must match exactly)
TOOL_DEFINITIONS = [
    {
        "name": "get_schema",
        "description": (
            "Return every table in the sales database with its columns, types and a few "
            "example rows. Call this first if you are unsure of table or column names."
        ),
        "strict": True,
        "input_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
    },
    {
        "name": "run_sql",
        "description": (
            "Run one read-only SQLite query (SELECT or WITH ... SELECT) on the sales database "
            f"and return up to {MAX_ROWS} rows as JSON. Use SQLite syntax: strftime('%Y-%m', order_date) "
            "for months, ROUND() for rounding. Aggregate in SQL instead of fetching raw rows."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "sql": {"type": "string", "description": "A single SELECT/WITH query."},
                "purpose": {"type": "string", "description": "One short sentence: what this query finds out."},
            },
            "required": ["sql", "purpose"],
            "additionalProperties": False,
        },
    },
    {
        "name": "make_chart",
        "description": (
            "Run a read-only SQL query and draw its result as a chart that the user will see. "
            "Use it when a trend, ranking or share is easier to see than to read."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "sql": {"type": "string", "description": "SELECT query that returns the chart data."},
                "chart_type": {"type": "string", "enum": ["bar", "line", "pie"]},
                "x": {"type": "string", "description": "Column for the x-axis (or pie labels)."},
                "y": {"type": "string", "description": "Numeric column for the y-axis (or pie values)."},
                "color": {"type": "string", "description": "Optional column to split series by; empty string for none."},
                "title": {"type": "string"},
            },
            "required": ["sql", "chart_type", "x", "y", "color", "title"],
            "additionalProperties": False,
        },
    },
]


class SQLError(ValueError):
    """The query was rejected or failed."""


def check_read_only(sql: str) -> str:
    """Return the cleaned query, or raise SQLError if it is not a single read-only query."""
    q = sql.strip().rstrip(";").strip()
    if not q:
        raise SQLError("Empty query.")
    if ";" in q:
        raise SQLError("Only one statement is allowed.")
    if not re.match(r"^(select|with)\b", q, re.IGNORECASE):
        raise SQLError("Only SELECT or WITH queries are allowed.")
    if _WRITE_WORDS.search(q):
        raise SQLError("The query contains a write or admin keyword, which is not allowed.")
    return q


@dataclass
class ToolBox:
    db_path: Path
    charts: list = field(default_factory=list)       # plotly figures made during the current turn
    tables: list = field(default_factory=list)       # (purpose, sql, DataFrame) for the UI

    def _connect(self) -> sqlite3.Connection:
        # mode=ro: SQLite itself refuses writes, as a second guard after check_read_only
        con = sqlite3.connect(f"file:{self.db_path.as_posix()}?mode=ro", uri=True, timeout=QUERY_TIMEOUT_S)
        return con

    def query(self, sql: str) -> pd.DataFrame:
        q = check_read_only(sql)
        con = self._connect()
        try:
            import time

            deadline = time.monotonic() + QUERY_TIMEOUT_S
            con.set_progress_handler(lambda: int(time.monotonic() > deadline), 10_000)
            return pd.read_sql_query(q, con)
        except (sqlite3.Error, pd.errors.DatabaseError) as e:
            raise SQLError(f"SQLite error: {e}") from e
        finally:
            con.close()

    # ---- tools -------------------------------------------------------------
    def get_schema(self) -> str:
        con = self._connect()
        try:
            out = {}
            tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
            for t in tables:
                cols = [{"name": c[1], "type": c[2]} for c in con.execute(f"PRAGMA table_info({t})")]
                n = con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                sample = pd.read_sql_query(f"SELECT * FROM {t} LIMIT 3", con).to_dict("records")
                out[t] = {"row_count": n, "columns": cols, "example_rows": sample}
            return json.dumps(out, default=str)
        finally:
            con.close()

    def run_sql(self, sql: str, purpose: str = "") -> str:
        df = self.query(sql)
        self.tables.append((purpose, sql, df))
        truncated = len(df) > MAX_ROWS
        return json.dumps(
            {
                "row_count": len(df),
                "truncated": truncated,
                "columns": list(df.columns),
                "rows": df.head(MAX_ROWS).to_dict("records"),
            },
            default=str,
        )

    def make_chart(self, sql: str, chart_type: str, x: str, y: str, color: str = "", title: str = "") -> str:
        df = self.query(sql)
        missing = [c for c in (x, y, color) if c and c not in df.columns]
        if missing:
            raise SQLError(f"Columns {missing} are not in the query result {list(df.columns)}.")
        if df.empty:
            raise SQLError("The query returned no rows, so there is nothing to chart.")
        kw = {"title": title}
        if chart_type == "pie":
            fig = px.pie(df, names=x, values=y, **kw)
        elif chart_type == "line":
            fig = px.line(df, x=x, y=y, color=color or None, markers=True, **kw)
        else:
            fig = px.bar(df, x=x, y=y, color=color or None, **kw)
        self.charts.append(fig)
        return json.dumps({"chart_created": True, "title": title, "points": len(df)})

    # ---- dispatch ----------------------------------------------------------
    def execute(self, name: str, args: dict) -> tuple[str, bool]:
        """Run a tool by name. Returns (result_text, is_error)."""
        try:
            if name == "get_schema":
                return self.get_schema(), False
            if name == "run_sql":
                return self.run_sql(args["sql"], args.get("purpose", "")), False
            if name == "make_chart":
                return self.make_chart(
                    args["sql"], args["chart_type"], args["x"], args["y"], args.get("color", ""), args.get("title", "")
                ), False
            return f"Unknown tool: {name}", True
        except SQLError as e:
            return str(e), True
        except (KeyError, TypeError) as e:
            return f"Bad tool input: {e}", True
