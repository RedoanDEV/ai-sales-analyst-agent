"""Streamlit chat UI for the AI Sales Analyst Agent.

Run:  streamlit run app.py
Credentials: ANTHROPIC_API_KEY in the environment or in .streamlit/secrets.toml,
or paste a key into the sidebar.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import anthropic
import streamlit as st

from agent import DEFAULT_MODEL, MODELS, ToolBox, run_agent

DB_PATH = Path(__file__).parent / "data" / "sales.db"

EXAMPLES = [
    "Which division grew fastest in 2026 compared with 2025?",
    "Show monthly revenue for each division as a line chart.",
    "Did we hit our monthly targets this year? Which months fell short?",
    "Who are our top 10 customers by revenue, and which regions are they in?",
    "Which region has the highest return and cancellation rate?",
    "How much revenue do we lose to discounts, by customer type?",
]

st.set_page_config(page_title="AI Sales Analyst Agent", page_icon="📊", layout="wide")


@st.cache_resource
def ensure_db() -> Path:
    if not DB_PATH.exists():
        from data.generate_data import build

        build(DB_PATH)
    return DB_PATH


def get_api_key() -> str | None:
    key = st.session_state.get("api_key") or os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        try:
            key = st.secrets.get("ANTHROPIC_API_KEY")
        except FileNotFoundError:
            key = None
    return key


# ---------------- sidebar ----------------
with st.sidebar:
    st.header("📊 AI Sales Analyst")
    st.caption("Ask business questions in plain English. A Claude agent writes SQL, runs it on the sales "
               "database, draws charts and explains the result.")
    model_label = st.selectbox("Model", list(MODELS), index=list(MODELS.values()).index(DEFAULT_MODEL))
    model = MODELS[model_label]
    if not (os.environ.get("ANTHROPIC_API_KEY")):
        st.text_input("Anthropic API key", type="password", key="api_key",
                      help="Used only for this session; never stored.")
    st.divider()
    st.subheader("Try asking")
    for q in EXAMPLES:
        if st.button(q, width="stretch"):
            st.session_state.pending = q
    st.divider()
    if st.button("🗑️ New conversation", width="stretch"):
        st.session_state.pop("history", None)
        st.session_state.pop("chat", None)
        st.rerun()
    st.caption("Data: Nodi Industries Ltd. is fictional; all data is synthetic (15k orders, Jan 2025 - Nov 2026).")

db = ensure_db()
st.session_state.setdefault("history", [])   # API message list (model memory)
st.session_state.setdefault("chat", [])      # what the UI shows

st.title("AI Sales Analyst Agent")
st.caption("Textiles · Cement · Steel — sales, targets, customers and regions")

# ---------------- replay previous turns ----------------
for turn in st.session_state.chat:
    with st.chat_message(turn["role"]):
        if turn["role"] == "assistant":
            if turn.get("steps"):
                with st.expander(f"🔎 Agent steps ({len(turn['steps'])})"):
                    for s in turn["steps"]:
                        st.markdown(s)
            for fig in turn.get("charts", []):
                st.plotly_chart(fig, width="stretch")
        st.markdown(turn["content"])

question = st.chat_input("Ask about sales, targets, customers, regions...") or st.session_state.pop("pending", None)
if not question:
    if not st.session_state.chat:
        st.info("👈 Pick an example question or type your own below.")
    st.stop()

api_key = get_api_key()
if not api_key:
    st.warning("Add an Anthropic API key in the sidebar to start.")
    st.stop()

st.session_state.chat.append({"role": "user", "content": question})
with st.chat_message("user"):
    st.markdown(question)

with st.chat_message("assistant"):
    client = anthropic.Anthropic(api_key=api_key)
    toolbox = ToolBox(db)
    steps_md: list[str] = []
    answer = ""
    history_len = len(st.session_state.history)
    failed = True
    status = st.status("Thinking...", expanded=True)
    try:
        for step in run_agent(client, toolbox, st.session_state.history, question, model=model):
            if step.kind == "tool_call":
                inp = step.tool_input
                if step.tool == "get_schema":
                    md = "**Reading the database schema**"
                else:
                    label = inp.get("purpose") or inp.get("title") or step.tool
                    md = f"**{'📈 ' if step.tool == 'make_chart' else '🧮 '}{label}**\n```sql\n{inp.get('sql', '')}\n```"
                steps_md.append(md)
                status.markdown(md)
            elif step.kind == "tool_result":
                if step.is_error:
                    md = f"⚠️ `{step.text}` — the agent will fix the query."
                    steps_md.append(md)
                    status.markdown(md)
                elif step.tool == "run_sql":
                    rows = json.loads(step.text)["row_count"]
                    status.caption(f"{rows} row(s) returned")
            elif step.kind == "answer":
                answer = step.text
        status.update(label=f"Done — {len(steps_md)} step(s)", state="complete", expanded=False)
        failed = False
    except anthropic.AuthenticationError:
        status.update(label="Error", state="error")
        answer = "❌ The API key was rejected. Check it in the sidebar."
    except anthropic.RateLimitError:
        status.update(label="Error", state="error")
        answer = "⏳ Rate limit reached. Wait a moment and try again."
    except anthropic.APIStatusError as e:
        status.update(label="Error", state="error")
        answer = f"❌ API error ({e.status_code}): {e.message}"
    except anthropic.APIConnectionError:
        status.update(label="Error", state="error")
        answer = "🌐 Could not reach the API. Check your internet connection."

    if failed:
        # roll back the unanswered turn so the saved conversation stays valid
        del st.session_state.history[history_len:]

    for fig in toolbox.charts:
        st.plotly_chart(fig, width="stretch")
    st.markdown(answer)
    if toolbox.tables:
        with st.expander("📋 Data behind this answer"):
            for purpose, sql, df in toolbox.tables:
                st.caption(purpose)
                st.dataframe(df, width="stretch", hide_index=True)

st.session_state.chat.append(
    {"role": "assistant", "content": answer, "steps": steps_md, "charts": list(toolbox.charts)}
)
