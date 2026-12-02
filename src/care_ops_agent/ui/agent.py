"""Talk-back for one week. Python supplies every number. A model may only rewrite."""

from __future__ import annotations

import logging
import math
import re
from typing import Any

from care_ops_agent.guards.numeric_fidelity import check_narrative
from care_ops_agent.llm import ask_model
from care_ops_agent.public.walkthrough import CHART_LIMIT

AGENT_SYSTEM = (
    "Answer the question in a few plain sentences. "
    "Use only names and numbers in the user message. "
    "Do not invent a rate, a count, a year, or a place. "
    "If a bar is hidden, do not guess its name or its gap."
)
PROMPT_TOKEN_CAP = 1800
_CHARS_PER_TOKEN = 3.5
_log = logging.getLogger(__name__)
NOT_CONFIGURED = "A hosted model is not configured."
MAX_QUESTION_CHARS = 500
LONG_QUESTION_NOTE = "That question is too long to send. Try a shorter one."
_INTERNAL_LINE = re.compile(r"answer only from this summary\.?", re.IGNORECASE)
_VISIBLE_KEYS = frozenset({
    "n_entities",
    "n_with_rate",
    "reporting_year",
    "source_label",
    "noun",
    "national_percent",
})
_GENERIC_NAME_WORDS = frozenset({
    "clinic", "health", "center", "hospital", "medical", "county", "care", "the", "and",
})
_PRE_SHOW_NUDGE = (
    "Look at the chart and table above, then tell me where you think care is worst, or press Show me."
)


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


def public_facts(facts: dict[str, Any]) -> dict[str, Any]:
    """Counts and the national rate. The named center and the gap stay out."""
    return {key: value for key, value in facts.items() if key in _VISIBLE_KEYS}


def _number_hits(text: str, value: float):
    target = round(float(value), 1)
    for match in re.finditer(r"(?<![\d.])(\d+(?:\.\d+)?)(?!\d)", text):
        if abs(round(float(match.group(1)), 1) - target) <= 0.05:
            yield match


def _has_number(text: str, value: float) -> bool:
    return next(_number_hits(text, value), None) is not None


def _states_gap(text: str, value: float) -> bool:
    """True when the gap's digits are used as a gap, not as the national rate."""
    for match in _number_hits(text, value):
        window = text[max(0, match.start() - 16): match.end() + 20]
        if re.search(r"\b(gap|points|worse)\b", window):
            return True
    return False


def _name_tokens(name: str) -> list[str]:
    return [
        part
        for part in re.split(r"[^a-z0-9]+", name)
        if len(part) >= 4 and part not in _GENERIC_NAME_WORDS
    ]


def _prompt_words() -> set[str]:
    words: set[str] = set()
    for prompt in example_prompts(1):
        words.update(re.findall(r"[a-z0-9]+", prompt.lower()))
    return words


def insight_matches(message: str, rows: list[dict[str, Any]] | None) -> bool:
    """True when the typed text names the furthest-behind place or its gap."""
    text = re.sub(r"\s+", " ", str(message or "").strip().lower())
    if not text:
        return False
    prompts = {re.sub(r"\s+", " ", prompt.strip().lower()) for prompt in example_prompts(1)}
    if text in prompts:
        return False
    worst = next((row for row in (rows or []) if row.get("gap_pp") is not None), None)
    if worst is None:
        return False
    name = re.sub(r"\s+", " ", str(worst.get("entity_name") or "").strip().lower())
    if name and name in text:
        return True
    blocked = _prompt_words()
    tokens = [part for part in _name_tokens(name) if part not in blocked]
    if tokens and all(re.search(rf"\b{re.escape(part)}\b", text) for part in tokens):
        return True
    gap = worst.get("gap_pp")
    if gap is None or not re.search(r"\b(gap|points)\b", text):
        return False
    return _has_number(text, float(gap))


def _strip_internal(text: str) -> str:
    cleaned = _INTERNAL_LINE.sub(" ", str(text or ""))
    return re.sub(r"[ \t]{2,}", " ", cleaned).strip()


def _flat(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def _leaks_finding(text: str, facts: dict[str, Any]) -> bool:
    lowered = re.sub(r"\s+", " ", text.lower().replace("-", " "))
    if "furthest behind" in lowered:
        return True
    name = re.sub(r"\s+", " ", str(facts.get("worst_name") or "").strip().lower())
    flat_name = _flat(name)
    if name and (name in lowered or (flat_name and flat_name in _flat(text))):
        return True
    tokens = _name_tokens(name)
    if tokens and all(re.search(rf"\b{re.escape(part)}\b", lowered) for part in tokens):
        return True
    gap = facts.get("worst_gap_pp")
    return gap is not None and _states_gap(lowered, float(gap))


def agent_draft(week: int, facts: dict[str, Any], *, revealed: bool = True) -> str:
    """A reply that already contains every number. A model may only rephrase it."""
    noun = str(facts.get("noun") or "places")
    sentences = [
        f"I looked at {facts['source_label']} for {facts['reporting_year']}.",
        f"{facts['n_with_rate']} of {facts['n_entities']} {noun} have a rate.",
    ]
    if not revealed:
        if "national_percent" in facts:
            sentences.append(f"The national rate is {facts['national_percent']} percent.")
        sentences.append(_PRE_SHOW_NUDGE)
        return " ".join(sentences)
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


def _count(value: Any) -> int | float | None:
    if value is None:
        return None
    number = float(value)
    if abs(number - round(number)) < 1e-6:
        return int(round(number))
    return round(number, 1)


def _bar(row: dict[str, Any]) -> dict[str, Any]:
    rate = row.get("rate")
    gap = row.get("gap_pp")
    bar: dict[str, Any] = {
        "name": str(row.get("entity_name") or ""),
        "state": str(row.get("state") or ""),
        "rate_percent": None if rate is None else round(float(rate) * 100.0, 1),
        "gap_pp": None if gap is None else round(float(gap), 1),
    }
    if row.get("entity_id"):
        bar["id"] = str(row["entity_id"])
    numerator = _count(row.get("numerator"))
    denominator = _count(row.get("denominator"))
    if numerator is not None:
        bar["numerator"] = numerator
    if denominator is not None:
        bar["denominator"] = denominator
    return bar


def _is_worst(bar: dict[str, Any], facts: dict[str, Any]) -> bool:
    """The named center, and every bar that shares its gap, stay hidden before Show me."""
    name = str(facts.get("worst_name") or "").strip().lower()
    if name and bar["name"].strip().lower() == name:
        return True
    gap = facts.get("worst_gap_pp")
    if gap is None or bar.get("gap_pp") is None:
        return False
    return abs(float(bar["gap_pp"]) - float(gap)) <= 0.05


def _visible_search(search: str, facts: dict[str, Any], *, revealed: bool) -> str:
    text = str(search or "").strip()
    if revealed or not text:
        return text
    name = str(facts.get("worst_name") or "").strip().lower()
    needle = text.lower()
    if name and (name in needle or (len(needle) >= 4 and needle in name)):
        return ""
    return text


def page_context(
    facts: dict[str, Any],
    rows: list[dict[str, Any]] | None,
    *,
    revealed: bool,
    table_rows: list[dict[str, Any]] | None = None,
    state: str = "",
    search: str = "",
) -> dict[str, Any]:
    """Grounded figures for one reply. Before Show me, the widest bar is left out."""
    ranked = sorted(
        (row for row in (rows or []) if row.get("gap_pp") is not None),
        key=lambda row: -float(row["gap_pp"]),
    )[:CHART_LIMIT]
    chart_bars = []
    hidden = 0
    for row in ranked:
        bar = _bar(row)
        if not revealed and _is_worst(bar, facts):
            hidden += 1
            continue
        chart_bars.append(bar)
    table = []
    for row in table_rows if table_rows is not None else ranked:
        bar = _bar(row)
        if bar["gap_pp"] is None and not bar["name"]:
            continue
        if not revealed and _is_worst(bar, facts):
            continue
        table.append(bar)
    base = facts if revealed else public_facts(facts)
    context: dict[str, Any] = {
        "source_label": base.get("source_label"),
        "reporting_year": base.get("reporting_year"),
        "noun": base.get("noun"),
        "n_entities": base.get("n_entities"),
        "n_with_rate": base.get("n_with_rate"),
        "national_percent": base.get("national_percent"),
        "filters": {"state_code": state, "name_contains": _visible_search(search, facts, revealed=revealed)},
        "chart": {
            "n_bars": len(ranked),
            "x_axis": "Points worse than the national rate",
            "y_axis": None,
            "bars": chart_bars,
            "hidden_bars": hidden,
        },
        "table": table,
    }
    if revealed:
        context["n_worse"] = facts.get("n_worse")
        context["threshold_pp"] = facts.get("threshold_pp")
        if facts.get("worst_name"):
            context["furthest"] = {
                "name": facts.get("worst_name"),
                "rate_percent": facts.get("worst_percent"),
                "gap_pp": facts.get("worst_gap_pp"),
            }
    return context


def _fallback_answer(question: str, context: dict[str, Any], *, revealed: bool) -> str:
    """An answer from the figures when no hosted model is available."""
    asked = str(question or "").strip()
    chart = context["chart"]
    parts: list[str] = []
    if asked and asked.lower() != "show me":
        parts.append(f'You asked: "{asked}"')
    parts.append(
        f"The chart on the page has {chart['n_bars']} bars. "
        f"Its horizontal axis is {chart['x_axis']}. Each bar is one place. "
        "Look at the chart and table above."
    )
    if context.get("national_percent") is not None:
        parts.append(f"The national rate is {context['national_percent']} percent.")
    parts.append(
        f"{context['n_with_rate']} of {context['n_entities']} {context['noun']} have a rate."
    )
    bars = chart["bars"]
    gaps = [bar["gap_pp"] for bar in bars if bar.get("gap_pp") is not None]
    if bars:
        listed = "; ".join(
            f"{bar['name']} at {bar['rate_percent']} percent, {bar['gap_pp']} points from the national rate"
            for bar in bars[:5]
        )
        parts.append(f"Bars I can use: {listed}.")
    if gaps:
        low, high = min(gaps), max(gaps)
        parts.append(f"The visible gaps run from {low} to {high} points.")
        skip = {
            float(chart["n_bars"]),
            float(context.get("n_entities") or -1),
            float(context.get("n_with_rate") or -1),
        }
        for number in context.get("question_numbers") or []:
            if any(abs(float(number) - item) <= 0.05 for item in skip):
                continue
            if abs(float(number) - low) <= 2:
                parts.append(
                    f"A claim of about {number} points is roughly the low end of those visible bars."
                )
            elif low <= float(number) <= high:
                parts.append(
                    f"A claim of about {number} points sits inside that range, not one gap for every bar."
                )
            else:
                parts.append(
                    f"A claim of about {number} points is outside the visible gaps, which run from {low} to {high}."
                )
    hidden = int(chart["hidden_bars"] or 0)
    if not revealed and hidden == 1:
        parts.append("One place is still hidden. Press Show me, or name that place, to see the widest gap.")
    elif not revealed and hidden > 1:
        parts.append(
            f"{hidden} places are still hidden. Press Show me, or name one of them, to see the widest gap."
        )
    furthest = context.get("furthest") or {}
    if revealed and furthest.get("name"):
        parts.append(
            f"The furthest behind is {furthest['name']} at {furthest['rate_percent']} percent, "
            f"{furthest['gap_pp']} points worse."
        )
    return " ".join(parts)


def estimate_tokens(text: str) -> int:
    """chars/3.5, rounded up. No tokenizer package."""
    return math.ceil(len(text) / _CHARS_PER_TOKEN) if text else 0


def _bar_cell(bar: dict[str, Any]) -> str:
    return f"{bar['name']}|{bar['rate_percent']}|{bar['gap_pp']}"


def build_model_prompt(question: str, context: dict[str, Any]) -> tuple[str, str, int]:
    """System text, user text, and the estimated token count of both together.

    The user text keeps the chart bars and drops the table. If that is still
    over the cap, the smallest-gap bars are dropped until it fits.
    """
    chart = context.get("chart") or {}
    bars = [bar for bar in chart.get("bars") or [] if bar.get("name")]
    asked = (question or "Show me the finding.").strip()

    def render(kept: list[dict[str, Any]], asked_text: str) -> str:
        gaps = [bar["gap_pp"] for bar in kept if bar.get("gap_pp") is not None]
        lines = [
            "Look at the chart and table above.",
            f"Q: {asked_text}",
            (
                f"national={context.get('national_percent')} "
                f"n={context.get('n_entities')} with_rate={context.get('n_with_rate')} "
                f"year={context.get('reporting_year')}"
            ),
            f"bars_on_chart={chart.get('n_bars')} hidden={chart.get('hidden_bars')}",
        ]
        if gaps:
            lines.append(f"visible_gaps={min(gaps)} to {max(gaps)}")
        furthest = context.get("furthest") or {}
        if furthest.get("name"):
            lines.append(
                f"furthest={furthest.get('name')}|{furthest.get('rate_percent')}|{furthest.get('gap_pp')}"
            )
        elif chart.get("hidden_bars"):
            lines.append("A widest bar is hidden. Do not name it or its gap.")
        lines.append("name|rate|gap: " + "; ".join(_bar_cell(bar) for bar in kept))
        return "\n".join(lines)

    kept = list(bars)
    user = render(kept, asked)
    while kept and estimate_tokens(AGENT_SYSTEM + user) > PROMPT_TOKEN_CAP:
        kept.pop()
        user = render(kept, asked)
    if estimate_tokens(AGENT_SYSTEM + user) > PROMPT_TOKEN_CAP:
        room = max(0, int((PROMPT_TOKEN_CAP * _CHARS_PER_TOKEN) - len(AGENT_SYSTEM) - 80))
        user = render([], asked[:room])
    size = estimate_tokens(AGENT_SYSTEM + user)
    _log.info("week1 groq prompt estimate_tokens=%s", size)
    return AGENT_SYSTEM, user, size


def _grounded(
    text: str,
    context: dict[str, Any],
    *,
    reason: str | None,
    backend: str = "deterministic",
) -> dict[str, Any]:
    checked = check_narrative(text, context)
    if not checked.ok:
        raise ValueError(f"answer produced numbers not in the page context: {checked.unknown}")
    return {
        "text": _strip_internal(text),
        "backend": backend,
        "fidelity": checked.to_dict(),
        "fallback_reason": reason,
    }


def agent_turn(
    week: int,
    facts: dict[str, Any],
    question: str = "",
    *,
    revealed: bool = True,
    rows: list[dict[str, Any]] | None = None,
    table_rows: list[dict[str, Any]] | None = None,
    state: str = "",
    search: str = "",
) -> dict[str, Any]:
    """The model answers the question from the page. Python only supplies figures and checks them."""
    del week
    context = page_context(
        facts,
        rows,
        revealed=revealed,
        table_rows=table_rows,
        state=state,
        search=search,
    )
    raw = str(question or "")
    if len(raw) > MAX_QUESTION_CHARS:
        answer = _fallback_answer("", context, revealed=revealed)
        return _grounded(answer, context, reason=LONG_QUESTION_NOTE)
    asked = raw.strip()
    context["question_numbers"] = [float(item) for item in re.findall(r"\d+(?:\.\d+)?", asked)]
    answer = _fallback_answer(asked, context, revealed=revealed)
    _system, payload, _size = build_model_prompt(asked, context)
    model = ask_model(_system, payload, context)
    if model is None:
        return _grounded(answer, context, reason=NOT_CONFIGURED)
    text = _strip_internal(str(model.get("text") or ""))
    if not text or (not revealed and _leaks_finding(text, facts)):
        reason = str(model.get("fallback_reason") or "") or "The hosted model named a hidden place."
        return _grounded(answer, context, reason=reason)
    if model.get("backend") != "groq":
        return _grounded(answer, context, reason=model.get("fallback_reason"))
    return {
        "text": text,
        "backend": "groq",
        "fidelity": model.get("fidelity"),
        "fallback_reason": None,
    }


def agent_caption(result: dict[str, Any]) -> str:
    """Honest line under the reply. It never names a secret."""
    reason = str(result.get("fallback_reason") or "")
    if result.get("backend") == "groq" and not reason:
        return "The hosted model wrote this. Numbers checked against the source data."
    if reason == "The hosted model changed a number.":
        return "The hosted model changed a number, so this answer uses the figures on the page. Numbers checked against the source data."
    if reason.startswith("The hosted model was busy"):
        return "The hosted model was busy (rate limit); this answer uses the page figures."
    if reason.startswith("The hosted model did not answer"):
        detail = reason if reason.endswith(".") else reason + "."
        return f"{detail} This answer uses the figures on the page. Numbers checked against the source data."
    if reason == "The hosted model named a hidden place.":
        return "The hosted model named a hidden place, so this answer uses the figures on the page. Numbers checked against the source data."
    if reason == LONG_QUESTION_NOTE:
        return "That question is too long to send. This answer uses the figures on the page. Numbers checked against the source data."
    return "A hosted model is not configured. This answer uses the figures on the page. Numbers checked against the source data."
