"""Offline tests: SQL safety, tools, and the agent loop with a fake Claude client (no API key needed)."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from agent import ToolBox, run_agent
from agent.tools import SQLError, check_read_only
from data.generate_data import build


@pytest.fixture(scope="session")
def db(tmp_path_factory) -> Path:
    return build(tmp_path_factory.mktemp("db") / "sales.db")


# ---------------- SQL safety ----------------
@pytest.mark.parametrize("sql", [
    "SELECT 1", "select * from orders limit 5;", "WITH t AS (SELECT 1 AS a) SELECT a FROM t",
])
def test_read_only_allows_selects(sql):
    assert check_read_only(sql)


@pytest.mark.parametrize("sql", [
    "DELETE FROM orders", "DROP TABLE orders", "SELECT 1; DROP TABLE orders",
    "UPDATE orders SET revenue_bdt = 0", "PRAGMA writable_schema=1", "ATTACH 'x.db' AS x", "",
])
def test_read_only_blocks_writes(sql):
    with pytest.raises(SQLError):
        check_read_only(sql)


def test_database_is_opened_read_only(db):
    tb = ToolBox(db)
    con = tb._connect()
    with pytest.raises(Exception):
        con.execute("DELETE FROM orders")
    con.close()


# ---------------- tools ----------------
def test_schema_lists_all_tables(db):
    schema = json.loads(ToolBox(db).get_schema())
    assert set(schema) == {"customers", "monthly_targets", "orders", "products"}
    assert schema["orders"]["row_count"] > 10_000


def test_run_sql_returns_rows(db):
    out = json.loads(ToolBox(db).run_sql(
        "SELECT p.division, SUM(o.revenue_bdt) AS rev FROM orders o JOIN products p USING(product_id) "
        "WHERE o.status='Delivered' GROUP BY 1 ORDER BY 1", "revenue by division"))
    assert [r["division"] for r in out["rows"]] == ["Cement", "Steel", "Textiles"]


def test_bad_sql_is_reported_as_tool_error(db):
    text, is_error = ToolBox(db).execute("run_sql", {"sql": "SELECT nope FROM orders", "purpose": ""})
    assert is_error and "no such column" in text


def test_make_chart(db):
    tb = ToolBox(db)
    text, is_error = tb.execute("make_chart", {
        "sql": "SELECT status, COUNT(*) AS n FROM orders GROUP BY 1", "chart_type": "pie",
        "x": "status", "y": "n", "color": "", "title": "Order status"})
    assert not is_error and len(tb.charts) == 1


def test_chart_with_missing_column_is_error(db):
    _, is_error = ToolBox(db).execute("make_chart", {
        "sql": "SELECT status FROM orders", "chart_type": "bar", "x": "status", "y": "n", "color": "", "title": ""})
    assert is_error


# ---------------- agent loop with a fake client ----------------
class FakeClient:
    """Plays back scripted responses and records each request."""

    def __init__(self, responses):
        self._responses = list(responses)
        self.requests = []
        self.beta = NS(messages=NS(create=self._create))

    def _create(self, **kwargs):
        self.requests.append({**kwargs, "messages": list(kwargs["messages"])})
        return self._responses.pop(0)


def tool_use(id_, name, inp):
    return NS(type="tool_use", id=id_, name=name, input=inp)


def text(t):
    return NS(type="text", text=t)


def test_agent_runs_tool_then_answers(db):
    client = FakeClient([
        NS(stop_reason="tool_use", content=[tool_use("t1", "run_sql", {
            "sql": "SELECT COUNT(*) AS n FROM orders", "purpose": "count orders"})]),
        NS(stop_reason="end_turn", content=[text("There are many orders.")]),
    ])
    history: list = []
    steps = list(run_agent(client, ToolBox(db), history, "How many orders?", model="claude-opus-5-5"))

    assert [s.kind for s in steps] == ["tool_call", "tool_result", "answer"]
    assert steps[-1].text == "There are many orders."
    # 2nd request carries the tool result for the right tool_use id, in one user message
    sent = client.requests[1]["messages"]
    assert sent[-1]["role"] == "user" and sent[-1]["content"][0]["tool_use_id"] == "t1"
    # fallback opt-in is sent for Opus 5.5
    assert client.requests[0]["fallbacks"] == "default"
    assert [m["role"] for m in history] == ["user", "assistant", "user", "assistant"]


def test_agent_reports_sql_errors_back_to_model(db):
    client = FakeClient([
        NS(stop_reason="tool_use", content=[tool_use("t1", "run_sql", {"sql": "DROP TABLE orders", "purpose": "x"})]),
        NS(stop_reason="end_turn", content=[text("ok")]),
    ])
    list(run_agent(client, ToolBox(db), [], "q", model="claude-haiku-5-5"))
    result = client.requests[1]["messages"][-1]["content"][0]
    assert result["is_error"] is True
    assert "fallbacks" not in client.requests[0]  # Haiku 5.5 has no server-side fallback


def test_agent_handles_refusal(db):
    client = FakeClient([NS(stop_reason="refusal", content=[])])
    steps = list(run_agent(client, ToolBox(db), [], "q"))
    assert steps[-1].kind == "answer" and "can't help" in steps[-1].text
