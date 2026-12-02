"""Talk-back for one week. Python supplies every number. A model may only rewrite."""

from __future__ import annotations

import re
from typing import Any

from care_ops_agent.guards.numeric_fidelity import check_narrative
from care_ops_agent.llm import narrate

AGENT_SYSTEM = (
    "You are the care-gap agent talking to a hiring manager. "
    "Rewrite the draft in a few plain sentences. "
    "Use ONLY numbers and names that already appear in the draft. "
    "Do not add a rate, a count, a year, or a place. "
    "Say what you looked at, what to do next, and why."
)
MAX_QUESTION_CHARS = 500
LONG_QUESTION_NOTE = "That question is too long to send. Try a shorter one."


def example_prompts(week: int) -> list[str]:
    return {
        1: [
            "Where is care worse than the national rate?",
            "How many places have a rate?",
            "What should we look at next?",
        ],
        2: [
            "Who is furthest behind?",
            "Is the widest gap a real gap?",
            "What should we do next?",
        ],
        3: [
            "What work is ready?",
            "Should we open a task?",
            "What is still not connected?",
        ],
        4: [
            "What should we close?",
            "Were the owner's records touched?",
            "What should we remember?",
        ],
    }.get(int(week), ["What should we remember from this week?"])


def _noun(source_label: str) -> str:
    label = source_label.lower()
    if "health center" in label:
        return "health centers"
    if "contract" in label:
        return "contracts"
    if "count" in label:
        return "counties"
    return "places"


def agent_facts(
    week: int,
    summary: dict[str, Any] | None,
    rows: list[dict[str, Any]] | None,
    definition: dict[str, Any] | None,
    *,
    open_tasks: int,
) -> dict[str, Any]:
    """Numbers the reply is allowed to say. Missing inputs become zeros, not guesses."""
    summary = summary or {}
    definition = definition or {}
    worst = next((row for row in (rows or []) if row.get("gap_pp") is not None), None)
    percent = summary.get("comparator")
    facts: dict[str, Any] = {
        "n_entities": int(summary.get("n_entities") or 0),
        "n_with_rate": int(summary.get("n_with_rate") or 0),
        "n_worse": int(summary.get("n_worse") or 0),
        "threshold_pp": int(summary.get("threshold_pp") or 0),
        "reporting_year": definition.get("year") or "",
        "source_label": str(definition.get("source_label") or "This file"),
        "noun": _noun(str(definition.get("source_label") or "")),
    }
    if int(week) >= 3:
        facts["open_tasks"] = int(open_tasks)
    if percent is not None:
        facts["national_percent"] = round(float(percent) * 100.0, 1)
    if worst is not None:
        facts["worst_name"] = str(worst.get("entity_name") or "")
        facts["worst_gap_pp"] = round(float(worst["gap_pp"]), 1)
        rate = worst.get("rate")
        if rate is not None:
            facts["worst_percent"] = round(float(rate) * 100.0, 1)
    return facts


def agent_draft(week: int, facts: dict[str, Any]) -> str:
    """A reply that already contains every number. A model may only rephrase it."""
    noun = str(facts.get("noun") or "places")
    sentences = [
        f"I looked at {facts['source_label']} for {facts['reporting_year']}.",
        f"{facts['n_with_rate']} of {facts['n_entities']} {noun} have a rate.",
    ]
    if "national_percent" in facts:
        sentences.append(f"The national rate is {facts['national_percent']} percent.")
        sentences.append(
            f"{facts['n_worse']} are at least {facts['threshold_pp']} points worse than that national rate."
        )
    else:
        sentences.append(f"{facts['n_worse']} are at least {facts['threshold_pp']} points worse.")
    if facts.get("worst_name") and "worst_percent" in facts and "worst_gap_pp" in facts:
        sentences.append(
            f"The furthest behind is {facts['worst_name']} at {facts['worst_percent']} percent, "
            f"{facts['worst_gap_pp']} points worse."
        )
    week_number = int(week)
    if week_number == 1:
        nxt = "Next, look at who is furthest behind."
    elif week_number == 2:
        nxt = "Next, open the work for that place."
    elif week_number == 3:
        count = int(facts.get("open_tasks") or 0)
        nxt = (
            f"{count} tasks from this visit are still open. "
            "Next, close this visit when the work is filed."
        )
    elif week_number == 4:
        count = int(facts.get("open_tasks") or 0)
        nxt = (
            f"{count} tasks from this visit are still open. "
            "Resolve closes only those. The owner's list stays as it is."
        )
    else:
        nxt = "Next, read the counts on this page again."
    sentences.append(nxt)
    return " ".join(sentences)


def agent_turn(week: int, facts: dict[str, Any], question: str = "") -> dict[str, Any]:
    """The question is included with its digits removed, so it cannot smuggle a new number."""
    draft = agent_draft(week, facts)
    if len(str(question or "")) > MAX_QUESTION_CHARS:
        checked = check_narrative(draft, facts)
        return {
            "text": draft,
            "backend": "deterministic",
            "fidelity": checked.to_dict(),
            "fallback_reason": LONG_QUESTION_NOTE,
        }
    asked = re.sub(r"\d+(?:\.\d+)?", "a number", str(question or "")).strip()
    if asked and asked.lower() != "show me":
        draft = f"The person asked: {asked} Answer only from this summary. {draft}"
    return narrate(draft, facts, system_prompt=AGENT_SYSTEM)


def agent_caption(result: dict[str, Any]) -> str:
    """Honest line for the panel. It never names a secret."""
    reason = str(result.get("fallback_reason") or "")
    if result.get("backend") == "groq" and not reason:
        return "The hosted model wrote this. Numbers checked against the source data."
    if reason == "The hosted model changed a number.":
        return "The hosted model changed a number, so this is the written summary. Numbers checked against the source data."
    if reason == "The hosted model did not answer.":
        return "The hosted model did not answer, so this is the written summary. Numbers checked against the source data."
    if reason == LONG_QUESTION_NOTE:
        return "That question is too long to send. Try a shorter one. This is the written summary. Numbers checked against the source data."
    return "This is the written summary. A hosted model was not used. Numbers checked against the source data."
