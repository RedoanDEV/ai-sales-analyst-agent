"""The agent loop: Claude plans, calls tools (SQL, charts), reads the results, and answers.

A manual loop (instead of the SDK's tool runner) so the UI can show every step
as it happens: which SQL ran, what came back, and which charts were drawn.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterator

import anthropic

from .tools import TOOL_DEFINITIONS, ToolBox

DEFAULT_MODEL = "claude-opus-5-5"
MODELS = {
    "Claude Opus 5.5 (best)": "claude-opus-5-5",
    "Claude Sonnet 5.5 (faster)": "claude-sonnet-5-5",
    "Claude Haiku 5.5 (cheapest)": "claude-haiku-5-5",
}
# Server-side refusal fallback is available on these models (not on Haiku 5.5)
_FALLBACK_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5"}
MAX_STEPS = 12  # safety cap on model calls per question

SYSTEM_PROMPT = """You are a senior business data analyst for Nodi Industries Ltd., a (fictional) Bangladeshi \
industrial group with three divisions: Textiles, Cement and Steel. Managers ask you questions in plain English \
and you answer them from the company's SQLite sales database.

How to work:
- Use the tools. Check the schema with get_schema if you are unsure of names; never invent columns.
- Answer with numbers from queries you ran, not from memory. Revenue is in Bangladeshi Taka (BDT); \
format large amounts as e.g. "BDT 12.4 crore" (1 crore = 10,000,000) or "BDT 3.2 lakh" (1 lakh = 100,000).
- Count only orders with status = 'Delivered' as sales, unless the question is about returns or cancellations. \
Say so in the answer when it matters.
- When a trend, ranking or share would be clearer as a picture, call make_chart (at most 2 charts per answer).
- If a query fails, read the error, fix the SQL and try again.

Your final answer: start with a one-line direct answer, then 2-5 short bullet points with the key numbers \
and one practical business recommendation where it fits. Keep it brief; managers read it on a phone. \
If the data cannot answer the question, say what is missing."""


@dataclass
class Step:
    kind: str                 # "tool_call" | "tool_result" | "answer" | "notice"
    text: str = ""
    tool: str = ""
    tool_input: dict = field(default_factory=dict)
    is_error: bool = False


def _final_text(content) -> str:
    return "\n".join(b.text for b in content if getattr(b, "type", "") == "text").strip()


def run_agent(
    client: anthropic.Anthropic,
    toolbox: ToolBox,
    history: list[dict],
    question: str,
    model: str = DEFAULT_MODEL,
) -> Iterator[Step]:
    """Answer `question`, yielding each step. `history` (API message list) is extended in place."""
    history.append({"role": "user", "content": question})
    toolbox.charts.clear()
    toolbox.tables.clear()

    extra = {}
    if model in _FALLBACK_MODELS:
        # On a policy decline the API re-runs the request on a fallback model inside the same call
        extra = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}

    for _ in range(MAX_STEPS):
        response = client.beta.messages.create(
            model=model,
            max_tokens=16000,
            system=SYSTEM_PROMPT,
            tools=TOOL_DEFINITIONS,
            messages=history,
            output_config={"effort": "medium"},
            cache_control={"type": "ephemeral"},  # reuse the cached prompt prefix across steps
            **extra,
        )
        # Keep the full content (including thinking blocks) so the next request is valid
        history.append({"role": "assistant", "content": response.content})

        if response.stop_reason == "refusal":
            yield Step("answer", "Sorry, I can't help with that request.")
            return
        if response.stop_reason == "max_tokens":
            yield Step("answer", _final_text(response.content) or "The answer was too long; please narrow the question.")
            return
        if response.stop_reason == "pause_turn":
            continue

        tool_uses = [b for b in response.content if b.type == "tool_use"]
        if response.stop_reason != "tool_use" or not tool_uses:
            yield Step("answer", _final_text(response.content))
            return

        # Run every tool call from this turn, then return all results in ONE user message
        results = []
        for block in tool_uses:
            yield Step("tool_call", tool=block.name, tool_input=dict(block.input))
            output, is_error = toolbox.execute(block.name, dict(block.input))
            yield Step("tool_result", text=output, tool=block.name, is_error=is_error)
            result = {"type": "tool_result", "tool_use_id": block.id, "content": output}
            if is_error:
                result["is_error"] = True
            results.append(result)
        history.append({"role": "user", "content": results})

    yield Step("answer", "I stopped after too many steps. Please ask a more specific question.")
