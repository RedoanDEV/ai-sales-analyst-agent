# 📊 AI Sales Analyst Agent

**Ask business questions in plain English and get answers backed by real SQL, charts and numbers.**

An LLM agent built on Claude (Anthropic API) that works like a junior data analyst for a manufacturing
group. It reads the database schema, writes SQLite queries, runs them through safe read-only tools,
fixes its own SQL when a query fails, draws charts, and replies with a short, manager-friendly summary
and a recommendation.

> *"Did we hit our monthly targets this year? Which months fell short?"*
> → the agent joins `orders` with `monthly_targets`, computes the gap per division and month, charts it, and explains it.


---

## Why this project
Large industrial groups have a lot of sales data, but managers wait days for analysts to pull reports.
This agent shows how **LLM agents + tool use** can turn a question into a checked, data-backed answer in seconds,
while keeping the database safe.

## Features
- **Agentic tool use.** Claude decides which tools to call (`get_schema`, `run_sql`, `make_chart`) and in what order, over several steps.
- **Self-correction.** SQL errors go back to the model as tool errors, so it reads the message and fixes its query.
- **Safe by design.** Two layers stop writes: a validator that allows only one `SELECT`/`WITH` statement, and a SQLite connection opened in read-only mode. There is also a query timeout and a row limit.
- **Transparent.** The UI shows every SQL query the agent ran and the data behind each answer, so users can verify it.
- **Charts.** The agent draws bar, line and pie charts with Plotly when a picture is clearer.
- **Business-friendly output.** Answers in BDT, using lakh and crore, with a recommendation.
- **Production touches.** Prompt caching across agent steps, a refusal fallback, typed API error handling, and a step cap.
- **Tested offline.** 19 pytest tests, including the agent loop with a fake Claude client, so CI needs no API key.

## Architecture

```mermaid
flowchart LR
    U[Manager] -->|question| UI[Streamlit chat UI]
    UI --> A[Agent loop<br/>agent/analyst.py]
    A -->|messages + tools| C[(Claude API)]
    C -->|tool_use| A
    A --> T[ToolBox<br/>agent/tools.py]
    T -->|read-only SQL| DB[(SQLite<br/>sales.db)]
    T -->|Plotly figure| UI
    A -->|final answer| UI
```

**The loop:** send the question and tool definitions → Claude returns `tool_use` blocks → run them → send back every
`tool_result` in one message → repeat until Claude answers (at most 12 steps).

## The data
`data/generate_data.py` builds a reproducible synthetic database for **Nodi Industries Ltd.**, a *fictional*
Bangladeshi group with **Textiles, Cement and Steel** divisions. It covers about 15,000 orders from Jan 2025 to Nov 2026,
with 240 customers across 8 regions, seasonality (construction slows in the monsoon), growth, discounts,
returns and monthly targets.

| Table | Contents |
|---|---|
| `orders` | date, customer, product, quantity, price, discount, revenue (BDT), status |
| `products` | 9 products in 3 divisions, with unit cost and list price |
| `customers` | type (Dealer / Corporate / Retail / Export Buyer), region, join date |
| `monthly_targets` | revenue target per division per month |

## Run it locally
```bash
git clone https://github.com/RedoanDEV/ai-sales-analyst-agent.git
cd ai-sales-analyst-agent
python -m venv .venv && .venv\Scripts\activate      # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python data/generate_data.py                          # builds data/sales.db (the app also does this on first run)
streamlit run app.py
```
Add your Anthropic API key in the sidebar, or set `ANTHROPIC_API_KEY` in your environment.
Pick a model in the sidebar: Claude Opus 5.5 (default), Sonnet 5.5 or Haiku 5.5.

**Deploy on Streamlit Community Cloud:** create a new app from this repo with `app.py` as the entry point.
Under *Settings → Secrets*, add `ANTHROPIC_API_KEY = "..."`.

## Tests
```bash
pytest -q
```
The tests cover SQL safety (blocking `DROP`, multiple statements and `PRAGMA`), the read-only connection, every tool,
and the agent loop. That includes tool-error feedback, refusal handling and the one-message tool-result format.

## Example questions
- Which division grew fastest in 2026 compared with 2025?
- Show monthly revenue for each division as a line chart.
- Who are our top 10 customers by revenue, and which regions are they in?
- Which region has the highest return and cancellation rate?
- How much revenue do we lose to discounts, by customer type?

## Project structure
```
app.py                 Streamlit chat UI
agent/analyst.py       agent loop, system prompt, model settings
agent/tools.py         tool definitions + safe SQL / chart execution
data/generate_data.py  synthetic database generator
tests/test_agent.py    offline tests (fake Claude client)
```

## Next steps
- Add a forecasting tool (next-quarter demand per division).
- Add scheduled weekly summary reports sent by email.
- Connect to a real data warehouse (PostgreSQL) with role-based access.

---
Built by [Redoanul Alam Mozumder](https://www.linkedin.com/in/redoan-mozumder-057ba9454/) · MIT License · All company data is synthetic.
