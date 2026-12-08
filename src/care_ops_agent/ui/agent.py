"""Talk-back for one week. Python supplies every number. A model may only rewrite."""

from __future__ import annotations

import logging
import math
import re
from typing import Any

from care_ops_agent.guards.numeric_fidelity import (
    FidelityResult,
    check_narrative,
    matches_allowed,
    numbers_in_text,
)
from care_ops_agent.llm import _adds_number_word, ask_model, spelled_number_values
from care_ops_agent.public.walkthrough import CHART_LIMIT, split_counts

AGENT_SYSTEM = (
    "Answer the person's claim or question first. "
    "Say whether the visible bars support it, partly support it, or do not support it, and cite the stats. "
    "Totals, location counts, and rows in this message are on the page. Discuss them. "
    "Do not claim one of those figures is missing. "
    "Do not list every place. Do not repeat the question. "
    "Use only names and numbers in the message. "
    "Patient counts on a place are patients in good control, patients in poor control, and the total. "
    "The count of places on the page is not a national sample size. "
    "Say that in plain words. Do not write a label that contains an underscore. "
    "Do not invent a rate, a count, a year, or a place. "
    "Every bar in this message is on the page. Do not say a bar was left off the chart. "
    "Use only this week's charts. Do not mention another week's chart."
)
PARTIAL_FIGURE = "A figure that was not on the page was left out."
CONNECTION_STATUS = "This answer uses the connection status for this visit."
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
            "Which place has the most patients in poor control?",
            "Which state has the worst care gap after patient count?",
            "What is still not connected?",
        ],
        3: [
            "Which attribute is most associated with the gap?",
            "Is that a cause?",
            "What shows up across states?",
        ],
        4: [
            "What is in the Tableau extract?",
            "Is a Tableau Public chart linked?",
            "What should we do next?",
        ],
        5: [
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
        facts["national_rate"] = float(percent)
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


def reveal_on_insight(week: int, message: str, rows: list[dict[str, Any]] | None) -> bool:
    """Weeks 1 and 2 reveal when the typed text names the hidden place. Later weeks do not."""
    return int(week) <= 2 and insight_matches(message, rows)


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


_PATIENT_CLUSTER = re.compile(
    r"good_control_patients\s*[:=]\s*(\d+(?:\.\d+)?)"
    r"(?:\s*[/,|]\s*|\s+)"
    r"poor_control_patients\s*[:=]\s*(\d+(?:\.\d+)?)"
    r"(?:\s*[/,|]\s*|\s+)"
    r"total_patients\s*[:=]\s*(\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
_KEY_VALUE = re.compile(
    r"\b([a-z][a-z0-9]*(?:_[a-z0-9]+)+)\s*[:=]\s*(\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
_SNAKE_KEY = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b", re.IGNORECASE)
_KEY_VALUE_PHRASE = {
    "good_control_patients": "{value} patients in good control",
    "poor_control_patients": "{value} patients in poor control",
    "total_patients": "{value} total patients",
    "locations_on_page": "{value} locations",
    "national_rate_percent": "a national rate of {value} percent",
    "locations_with_a_rate": "{value} locations with a rate",
    "bars_on_chart": "{value} bars on the chart",
    "chart_share_percent": "{value} percent of locations",
    "visible_bars": "{value} bars",
    "gap_min": "a smallest gap of {value}",
    "gap_max": "a largest gap of {value}",
    "gap_median": "a median gap of {value}",
    "bars_above_national": "{value} bars above the national rate",
    "within_points": "{value} points",
    "workbook_rows": "{value} rows",
    "open_tasks": "{value} open tasks",
    "with_a_rate": "{value} with a rate",
    "hidden_bars": "{value} hidden bars",
    "visible_gaps": "gaps of {value}",
}
_KEY_WORD = {
    "good_control_patients": "patients in good control",
    "poor_control_patients": "patients in poor control",
    "total_patients": "total patients",
    "locations_on_page": "locations on the page",
    "national_rate_percent": "national rate",
    "locations_with_a_rate": "locations with a rate",
    "bars_on_chart": "bars on the chart",
    "chart_share_percent": "share of locations",
    "visible_bars": "visible bars",
    "gap_min": "smallest gap",
    "gap_max": "largest gap",
    "gap_median": "median gap",
    "bars_above_national": "bars above the national rate",
    "within_points": "points",
    "workbook_rows": "workbook rows",
    "open_tasks": "open tasks",
    "with_a_rate": "with a rate",
    "hidden_bars": "hidden bars",
    "visible_gaps": "visible gaps",
    "tableau_linked": "linked chart",
}


def _plain_prompt_keys(text: str) -> str:
    """Turn leaked prompt labels into plain words. A label the reply does not need is dropped."""

    def cluster(match: re.Match[str]) -> str:
        return (
            f"{match.group(1)} patients in good control, "
            f"{match.group(2)} in poor control, {match.group(3)} total"
        )

    def key_value(match: re.Match[str]) -> str:
        phrase = _KEY_VALUE_PHRASE.get(match.group(1).lower())
        if phrase is None:
            return match.group(2)
        return phrase.format(value=match.group(2))

    def key_word(match: re.Match[str]) -> str:
        return _KEY_WORD.get(match.group(0).lower(), "")

    cleaned = _PATIENT_CLUSTER.sub(cluster, text)
    cleaned = _KEY_VALUE.sub(key_value, cleaned)
    cleaned = _SNAKE_KEY.sub(key_word, cleaned)
    cleaned = cleaned.replace(" / ", ", ")
    cleaned = re.sub(r"\s+([,.;:])", r"\1", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    return cleaned.strip()


def _strip_internal(text: str) -> str:
    cleaned = _INTERNAL_LINE.sub(" ", str(text or ""))
    return _plain_prompt_keys(cleaned)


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
    if gap is None or not _has_number(lowered, float(gap)):
        return False
    national = facts.get("national_percent")
    if national is not None and abs(float(national) - float(gap)) <= 0.05:
        return _states_gap(lowered, float(gap))
    return True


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


def _bar(row: dict[str, Any], direction: str = "") -> dict[str, Any]:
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
    good, bad = split_counts(row.get("numerator"), row.get("denominator"), direction)
    if good is not None:
        bar["good_count"] = good
        bar["bad_count"] = bad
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
    limit: int = CHART_LIMIT,
    hide_worst: bool = False,
    order: str = "gap",
) -> dict[str, Any]:
    """Grounded figures for one reply. The bars are the ones on this page."""
    direction = str(facts.get("direction") or "")
    pool = [row for row in (rows or []) if row.get("gap_pp") is not None]
    if order == "none":
        pool = []
    elif order == "volume":
        def _volume(row: dict[str, Any]) -> float:
            _good, bad = split_counts(row.get("numerator"), row.get("denominator"), direction)
            return -1.0 if bad is None else float(bad)

        pool.sort(key=lambda row: (-_volume(row), str(row.get("entity_name") or "")))
    else:
        pool.sort(key=lambda row: -float(row["gap_pp"]))
    ranked = pool[:limit] if limit else []
    chart_bars = []
    hidden = 0
    for row in ranked:
        bar = _bar(row, direction)
        if hide_worst and not revealed and _is_worst(bar, facts):
            hidden += 1
            continue
        chart_bars.append(bar)
    table = []
    for row in table_rows if table_rows is not None else ranked:
        bar = _bar(row, direction)
        if bar["gap_pp"] is None and not bar["name"]:
            continue
        if hide_worst and not revealed and _is_worst(bar, facts):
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
            "n_bars": len(chart_bars),
            "x_axis": (
                "Patients in poor control" if order == "volume"
                else "Points worse than the national rate" if chart_bars else ""
            ),
            "y_axis": None,
            "bars": chart_bars,
            "hidden_bars": hidden,
        },
        "table": table,
    }
    if revealed:
        context["n_worse"] = facts.get("n_worse")
        context["threshold_pp"] = facts.get("threshold_pp")
        worst_name = str(facts.get("worst_name") or "")
        if order == "gap" and worst_name:
            context["furthest"] = {
                "name": worst_name,
                "rate_percent": facts.get("worst_percent"),
                "gap_pp": facts.get("worst_gap_pp"),
            }
    return context


def _median(values: list[float]) -> float | None:
    ordered = sorted(values)
    count = len(ordered)
    if count == 0:
        return None
    middle = count // 2
    if count % 2:
        return round(ordered[middle], 1)
    return round((ordered[middle - 1] + ordered[middle]) / 2.0, 1)


def _attach_stats(context: dict[str, Any]) -> None:
    """Derived counts the model may cite. Computed only from bars already allowed on the page."""
    chart = context.get("chart") or {}
    bars = list(chart.get("bars") or [])
    gaps = [float(bar["gap_pp"]) for bar in bars if bar.get("gap_pp") is not None]
    national = context.get("national_percent")
    n_bars = int(chart.get("n_bars") or 0)
    n_entities = context.get("n_entities") or 0
    stats: dict[str, Any] = {
        "visible_bars": len(bars),
        "gap_min": round(min(gaps), 1) if gaps else None,
        "gap_max": round(max(gaps), 1) if gaps else None,
        "gap_median": _median(gaps),
        "within_points": 3,
        "bars_above_national": sum(
            1
            for bar in bars
            if national is not None
            and bar.get("rate_percent") is not None
            and float(bar["rate_percent"]) > float(national)
        ),
    }
    if n_entities and n_bars:
        stats["chart_share_percent"] = round(100.0 * float(n_bars) / float(n_entities), 1)
    claims = []
    for number in context.get("question_numbers") or []:
        points = round(float(number), 1)
        claims.append({
            "points": points,
            "bars_at_least": sum(1 for gap in gaps if gap + 1e-9 >= points),
            "bars_within_3": sum(1 for gap in gaps if abs(gap - points) <= 3),
        })
    stats["claims"] = claims
    context["stats"] = stats


def _asks_about_state(question: str) -> bool:
    """A question about a state uses the state table, not the center bars."""
    return re.search(r"\bstates?\b", question or "", re.IGNORECASE) is not None


def _is_next_question(question: str) -> bool:
    text = re.sub(r"[^a-z\s]", "", str(question or "").lower())
    text = re.sub(r"\s+", " ", text).strip()
    return (
        text in {"what should we look at next", "what should we do next", "what should we close"}
        or "look at next" in text
        or "do next" in text
    )


def _next_suggestion(context: dict[str, Any], *, revealed: bool) -> str:
    chart = context.get("chart") or {}
    stats = context.get("stats") or {}
    low, high = stats.get("gap_min"), stats.get("gap_max")
    span = f"The visible gaps run from {low} to {high} points." if low is not None else ""
    furthest = context.get("furthest") or {}
    if revealed and furthest.get("name"):
        return (
            f"Look next at {furthest['name']}. Its gap is {furthest['gap_pp']} points, "
            f"the widest on the chart. {span} Then decide whether that gap is large enough to open work."
        ).strip()
    hidden = int(chart.get("hidden_bars") or 0)
    hidden_note = " Press Show me to name the widest gap before choosing where to open work." if hidden else ""
    return f"Look next at the wider bars on the chart. {span}{hidden_note}".strip()


def _connection_answer() -> str:
    from care_ops_agent.act import asana_ready, salesforce_ready
    from care_ops_agent.public.integrations import configured_tableau_url

    asana = "connected" if asana_ready() else "not connected"
    salesforce = "connected" if salesforce_ready() else "not connected"
    tableau = "linked" if configured_tableau_url() else "not linked"
    return (
        f"Asana is {asana}. Salesforce is {salesforce}. "
        f"A Tableau Public chart is {tableau}."
    )


def _owner_answer() -> str:
    return (
        "The owner's records were not touched. "
        "This visit only opens and closes its own tasks. "
        "The owner's original list stays as it is."
    )


def _remember_answer(context: dict[str, Any], *, revealed: bool) -> str:
    furthest = context.get("furthest") if revealed else None
    if furthest and furthest.get("name"):
        return (
            f"Remember {furthest['name']} at {furthest['gap_pp']} points worse than the national rate. "
            "The owner's original list stays as it is."
        )
    return "Remember the places on this page. The owner's original list stays as it is."


def _patient_total(bar: dict[str, Any]) -> float | None:
    if bar.get("denominator") is not None:
        return float(bar["denominator"])
    if bar.get("good_count") is None or bar.get("bad_count") is None:
        return None
    return float(bar["good_count"]) + float(bar["bad_count"])


def _week_two_answer(question: str, context: dict[str, Any]) -> str:
    """This page's poor-control ranking and the state severity list."""
    bars = list((context.get("chart") or {}).get("bars") or [])
    parts = [
        f"This file has {context.get('n_entities')} locations, "
        f"and {context.get('n_with_rate')} have a rate."
    ]
    counts = []
    for bar in bars:
        if bar.get("good_count") is None or bar.get("rate_percent") is None:
            continue
        counts.append(
            f"{bar['name']} is {bar['rate_percent']} percent, "
            f"{bar['good_count']} good control (patients) and {bar['bad_count']} poor control (patients)"
        )
    if counts:
        parts.append("Counts behind each percentage: " + "; ".join(counts) + ".")
    if bars and bars[0].get("bad_count") is not None:
        top = bars[0]
        parts.append(
            f"{top['name']} has the most patients in poor control, {top['bad_count']} patients."
        )
    asked_gap = question.lower()
    if "real" in asked_gap and "gap" in asked_gap and bars:
        widest = max(bars, key=lambda bar: float(bar.get("gap_pp") or 0))
        total = _patient_total(widest)
        if total is not None and float(total) < _SMALL_PATIENT_COUNT:
            shown = int(total) if float(total).is_integer() else total
            parts.append(
                f"{widest['name']} has only {shown} patients, so that percentage rests on a small count."
            )
    severity = list(context.get("severity") or [])
    if severity:
        lead = severity[0]
        parts.append(
            f"The most severe state is {lead['state']}, rank {lead.get('rank', 1)}, "
            f"shrunk gap {lead.get('shrunk_gap_points')} points, Cohen's h {lead['effect']}, "
            f"Wilson {lead.get('ci_low')} to {lead.get('ci_high')} "
            f"({lead.get('centers')} centers, {lead['patients']} patients)."
        )
        flagged = [f"{item['state']} ({', '.join(item['flags'])})" for item in severity if item.get("flags")]
        if flagged:
            parts.append(
                "Assumption notes: " + "; ".join(flagged) + ". "
                "Small N, few centers, missing rates, and uneven center size are flagged. This is not an ANOVA."
            )
    asked = question.lower()
    if "not connected" in asked or "salesforce" in asked or "asana" in asked:
        parts.append(_connection_answer())
    return " ".join(parts)


def _association_answer(context: dict[str, Any]) -> str:
    rows = list(context.get("associations") or [])
    national = list(context.get("national_associations") or [])
    if not rows and not national:
        return (
            "Center attributes are not loaded, so this page cannot rank them. "
            "An association is not a cause."
        )
    lead = (rows or national)[0]
    where = lead.get("state") or "US"
    text = (
        f"In {where}, {lead['label']} has the strongest association with the gap, "
        f"correlation {lead['correlation']} across {lead['centers']} centers. "
        "This is an association, not a cause."
    )
    if national and (not rows or national[0]["attribute"] != lead.get("attribute")):
        top = national[0]
        text += (
            f" Across states, {top['label']} leads, correlation {top['correlation']}."
        )
    return text


def _later_week_answer(question: str, context: dict[str, Any], *, revealed: bool, week_number: int) -> str:
    """Weeks 3, 4, and 5. Each one uses only the figures on that page."""
    asked = question.lower()
    if "not connected" in asked:
        return _connection_answer()
    if "owner" in asked and "record" in asked:
        return _owner_answer()
    if "remember" in asked:
        return _remember_answer(context, revealed=revealed)
    if week_number == 3:
        return _association_answer(context)
    if week_number == 4:
        if context.get("tableau_linked"):
            return "A Tableau Public chart is linked on this page. The extract is the download on this page."
        return "Download the extract on this page. A Tableau Public chart is not linked yet."
    if "ready" in asked:
        count = context.get("workbook_rows")
        if count is None:
            return "The review spreadsheet is the work list for this week."
        gaps = "gap" if int(count) == 1 else "gaps"
        return (
            f"The review spreadsheet has the {count} widest {gaps}, "
            "with the rate and the patient counts."
        )
    if "task" in asked:
        if revealed and "open_tasks" in context:
            count = context["open_tasks"]
            if week_number >= 5:
                return f"Resolve closes {count} tasks from this visit. The owner's list stays as it is."
            return f"{count} tasks from this visit are still open."
        return "The task count stays hidden until Show me. The spreadsheet is the review list."
    if week_number >= 5:
        return "Resolve closes only this visit's tasks. The owner's list stays as it is."
    return (
        "This week ranks poor control (patients). "
        "That is a different list from the percentage gaps. The spreadsheet is the review list."
    )


def _fallback_answer(question: str, context: dict[str, Any], *, revealed: bool) -> str:
    """An answer from the figures when no hosted model is available."""
    asked = str(question or "").strip()
    chart = context["chart"]
    week_number = int(context.get("week") or 1)
    if "work product" in asked.lower():
        count = context.get("workbook_rows")
        if count is None:
            return (
                "The work products are on this page. The review spreadsheet lists the widest gaps, "
                "with the rate and the patient counts. Asana and Salesforce tasks opened for this visit "
                "are listed with that spreadsheet."
            )
        gaps = "gap" if int(count) == 1 else "gaps"
        return (
            f"The work products are on this page. The review spreadsheet has the {count} widest {gaps}, "
            "with the rate and the patient counts. Asana and Salesforce tasks opened for this visit "
            "are listed with that spreadsheet."
        )
    if week_number >= 2 and (
        "not connected" in asked.lower() or ("owner" in asked.lower() and "record" in asked.lower())
        or "remember" in asked.lower()
    ):
        return _later_week_answer(asked, context, revealed=revealed, week_number=week_number)
    if _is_next_question(asked) and week_number >= 3:
        if revealed and "open_tasks" in context and week_number >= 5:
            count = context["open_tasks"]
            return (
                f"Resolve closes {count} tasks from this visit. The owner's list stays as it is."
            )
        if week_number >= 5:
            return (
                "The close-out count stays hidden until Show me. "
                "Resolve closes only this visit's tasks. The owner's list stays as it is."
            )
        return _later_week_answer(asked, context, revealed=revealed, week_number=week_number)
    if _is_next_question(asked):
        return _next_suggestion(context, revealed=revealed)
    if week_number == 2:
        return _week_two_answer(asked, context)
    if week_number >= 3:
        return _later_week_answer(asked, context, revealed=revealed, week_number=week_number)
    parts: list[str] = []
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
    if week_number >= 5 and revealed and "open_tasks" in context:
        count = context["open_tasks"]
        if week_number >= 5:
            parts.append(
                f"{count} tasks from this visit are still open. "
                "Resolve closes only those. The owner's list stays as it is."
            )
        else:
            parts.append(
                f"File the work for the place furthest behind. {count} tasks from this visit are still open."
            )
    elif week_number == 4:
        parts.append("The close-out count stays hidden until Show me. The owner's list stays as it is.")
    elif week_number == 3:
        parts.append("The task count stays hidden until Show me.")
    return " ".join(parts)


def estimate_tokens(text: str) -> int:
    """chars/3.5, rounded up. No tokenizer package."""
    return math.ceil(len(text) / _CHARS_PER_TOKEN) if text else 0


def _patient_total(bar: dict[str, Any]) -> int | float | None:
    denominator = bar.get("denominator")
    if denominator is not None:
        value = float(denominator)
    else:
        good, bad = bar.get("good_count"), bar.get("bad_count")
        if good is None or bad is None:
            return None
        value = float(good) + float(bad)
    return int(value) if value.is_integer() else value


def _bar_cell(bar: dict[str, Any], *, with_counts: bool) -> str:
    name = str(bar["name"]).replace("|", "/").replace(";", ",")
    cell = f"{name}|{bar['rate_percent']}|{bar['gap_pp']}"
    if with_counts and bar.get("bad_count") is not None:
        cell += (
            f"|good_control_patients={bar['good_count']}"
            f"|poor_control_patients={bar['bad_count']}"
        )
        total = _patient_total(bar)
        if total is not None:
            cell += f"|total_patients={total}"
    return cell


def build_model_prompt(question: str, context: dict[str, Any]) -> tuple[str, str, int]:
    """System text, user text, and the estimated token count of both together.

    The user text keeps the chart bars and drops the table. If that is still
    over the cap, the smallest-gap bars are dropped until it fits.
    """
    chart = context.get("chart") or {}
    bars = [bar for bar in chart.get("bars") or [] if bar.get("name")]
    asked = (question or "Show me the finding.").strip()
    if context.get("question_numbers") is None:
        context["question_numbers"] = _figures_outside_names(
            asked,
            [str(bar.get("name") or "") for bar in bars],
        )
    _attach_stats(context)

    def render(kept: list[dict[str, Any]], asked_text: str) -> str:
        state_only = bool(context.get("state_only"))
        severity = list(context.get("severity") or []) if state_only else []
        gaps = [] if state_only else [bar["gap_pp"] for bar in kept if bar.get("gap_pp") is not None]
        with_counts = int(context.get("week") or 1) >= 2
        lines = [
            "state_severity" if state_only else "Look at the chart and table above.",
            f"Q: {asked_text}",
            (
                f"national_rate_percent={context.get('national_percent')} "
                f"locations_on_page={context.get('n_entities')} "
                f"locations_with_a_rate={context.get('n_with_rate')} "
                f"year={context.get('reporting_year')}"
            ),
            f"week={context.get('week') or 1}",
        ]
        if not state_only:
            lines.append(f"bars_on_chart={chart.get('n_bars')} hidden={chart.get('hidden_bars')}")
        if with_counts:
            lines.append(
                f"locations_on_page={context.get('n_entities')} "
                f"with_a_rate={context.get('n_with_rate')} These totals are on the page."
            )
        if context.get("workbook_rows") is not None:
            lines.append(f"workbook_rows={context['workbook_rows']}")
        if context.get("open_tasks") is not None:
            lines.append(f"open_tasks={context['open_tasks']}")
        if context.get("tableau_linked") is not None:
            lines.append(f"tableau_linked={context['tableau_linked']}")
        if context.get("plan_note"):
            lines.append(str(context["plan_note"]))
        if gaps and not state_only:
            lines.append(f"visible_gaps={min(gaps)} to {max(gaps)}")
        stats = {} if state_only else (context.get("stats") or {})
        if stats:
            lines.append(
                f"visible_bars={stats.get('visible_bars')} gap_min={stats.get('gap_min')} "
                f"gap_max={stats.get('gap_max')} gap_median={stats.get('gap_median')}"
            )
            lines.append(
                f"bars_above_national={stats.get('bars_above_national')} "
                f"chart_share_percent={stats.get('chart_share_percent')} within_points={stats.get('within_points')}"
            )
            for claim in stats.get("claims") or []:
                lines.append(
                    f"quote_{claim['points']}: at_least={claim['bars_at_least']} within_3={claim['bars_within_3']}"
                )
        if not state_only:
            furthest = context.get("furthest") or {}
            if furthest.get("name"):
                lines.append(
                    f"furthest={furthest.get('name')}|{furthest.get('rate_percent')}|{furthest.get('gap_pp')}"
                )
            elif chart.get("hidden_bars"):
                lines.append("A widest bar is hidden. Do not name it or its gap.")
        if severity:
            for item in severity[:10]:
                lines.append(
                    f"rank={item.get('rank')} state={item['state']} "
                    f"shrunk_gap_points={item.get('shrunk_gap_points')} cohen_h={item['effect']} "
                    f"wilson_low={item.get('ci_low')} wilson_high={item.get('ci_high')} "
                    f"centers={item.get('centers')} patients={item['patients']}"
                )
        for item in (context.get("associations") or [])[:5]:
            lines.append(
                f"association {item['state']} {item['label']} correlation={item['correlation']} "
                f"centers={item['centers']}"
            )
        for item in (context.get("national_associations") or [])[:5]:
            lines.append(
                f"national_association {item['label']} correlation={item['correlation']} "
                f"centers={item['centers']}"
            )
        if context.get("association_note"):
            lines.append(str(context["association_note"]))
        if not state_only:
            label = "center_chart\nname|rate|gap: " if with_counts else "name|rate|gap: "
            lines.append(label + "; ".join(_bar_cell(bar, with_counts=with_counts) for bar in kept))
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


def _sentences(text: str) -> list[str]:
    """Split on sentence ends. Abbreviations such as P.C. and Inc. stay in the name."""

    def _hold(match: re.Match[str]) -> str:
        mark = "\u0001" if match.group(4) == "." else "\u0002"
        return f"{match.group(1)}{match.group(2)}{match.group(3)}{mark}"

    def _hold_abbrev(match: re.Match[str]) -> str:
        return match.group(0).replace(".", "\u0003")

    shielded = re.sub(
        r"\b(?:[A-Z]\.){2,}|\b(?:Inc|Ltd|Corp|Jr|Sr|Dr|Mr|Mrs|Ms)\.",
        _hold_abbrev,
        text.strip(),
        flags=re.IGNORECASE,
    )
    protected = re.sub(r"(?m)(^|\n)(\s*)(\d{1,2})([.)])(?=\s)", _hold, shielded)
    parts = [part.strip() for part in re.split(r"(?<=[.!?])\s+", protected) if part.strip()]
    return [part.replace("\u0001", ".").replace("\u0002", ")").replace("\u0003", ".") for part in parts]


def _for_figure_check(sentence: str) -> str:
    """List markers and week or step numbers are not data the page has to support."""
    text = sentence.strip()
    if re.fullmatch(r"\d{1,2}[.)]?", text):
        return ""
    text = re.sub(r"^\d{1,2}[.)]\s+", "", text)
    text = re.sub(r"\b(?:weeks?|steps?|items?|parts?)\s+\d{1,2}\b", " ", text, flags=re.IGNORECASE)
    return text.strip()


def _chart_patient_counts(context: dict[str, Any]) -> list[tuple[float | None, float | None, float | None]]:
    rows = []
    for bar in (context.get("chart") or {}).get("bars") or []:
        good = bar.get("good_count")
        bad = bar.get("bad_count")
        total = bar.get("denominator")
        if total is None and good is not None and bad is not None:
            total = float(good) + float(bad)
        rows.append((
            None if good is None else float(good),
            None if bad is None else float(bad),
            None if total is None else float(total),
        ))
    return rows


def _near_derived(value: float, true: float) -> bool:
    """Whole-number rounding for a larger figure, and a tenth for a small share."""
    if abs(true) >= 10:
        return abs(value - true) <= 0.51
    return abs(value - true) <= 0.15


def _is_derived_figure(value: float, context: dict[str, Any]) -> bool:
    """A share or a total that is just the page counts added or divided."""
    counts = _chart_patient_counts(context)
    goods = [good for good, _bad, _total in counts if good is not None]
    bads = [bad for _good, bad, _total in counts if bad is not None]
    totals = [total for _good, _bad, total in counts if total is not None]
    summed = [sum(group) for group in (goods, bads, totals) if group]
    for true in summed:
        if abs(value - true) <= 0.51:
            return True
    ratios: list[float] = []

    def add_ratio(numerator: float | None, denominator: float | None) -> None:
        if numerator is None or denominator is None or denominator == 0:
            return
        ratios.append(100.0 * float(numerator) / float(denominator))

    chart = context.get("chart") or {}
    add_ratio(chart.get("n_bars"), context.get("n_entities"))
    add_ratio(context.get("n_with_rate"), context.get("n_entities"))
    sum_good = sum(goods) if goods else None
    sum_bad = sum(bads) if bads else None
    sum_total = sum(totals) if totals else None
    for good, bad, total in counts:
        add_ratio(good, total)
        add_ratio(bad, total)
        add_ratio(good, bad)
        add_ratio(bad, good)
        add_ratio(good, sum_good)
        add_ratio(bad, sum_bad)
        add_ratio(total, sum_total)
    return any(_near_derived(value, true) for true in ratios)


def _reply_figures(text: str, context: dict[str, Any], prompt: str = "") -> FidelityResult:
    """A figure is allowed when it is on the page or in the prompt the model was given."""
    result = check_narrative(text, context)
    shown = numbers_in_text(prompt)
    unknown = [
        value
        for value in result.unknown
        if not _is_derived_figure(value, context) and not matches_allowed(value, shown)
    ]
    return FidelityResult(ok=not unknown, unknown=unknown)


def _spelled_numbers_on_page(sentence: str, context: dict[str, Any], prompt: str) -> bool:
    """True when every spelled number is a count the page or the prompt already has."""
    from care_ops_agent.guards.numeric_fidelity import allowed_numbers

    values = spelled_number_values(sentence) - spelled_number_values(prompt)
    if not values:
        return True
    allowed = allowed_numbers(context) | numbers_in_text(prompt)
    return all(matches_allowed(value, allowed) for value in values)


_COUNT_TOPIC = re.compile(
    r"\b(tasks?|resolv\w*|close-?outs?|still open|open from)\b",
    re.IGNORECASE,
)
_DENIES_VISIBLE = re.compile(
    r"cannot show|can't show|can not show|not on the page|left out|nothing is there|isn't there|is not there",
    re.IGNORECASE,
)
_DENIES_PARAPHRASE = re.compile(
    r"\bunavailable\b"
    r"|(?:doesn't|does not|don't|do not|cannot|can't) (?:have|include|give|provide|show|say|see|find)"
    r"|not (?:shown|provided|given|available|listed|included)"
    r"|no (?:total|information|data|figures|counts)",
    re.IGNORECASE,
)
_DENIAL_TOPIC = re.compile(
    r"\b(totals?|locations|health centers?|patients|counts|on|off)\b",
    re.IGNORECASE,
)
_PATIENT_FIGURES = (
    (re.compile(r"(\d+(?:\.\d+)?)\s+patients?\s+on\b", re.IGNORECASE), "good_count"),
    (re.compile(r"(\d+(?:\.\d+)?)\s+patients?\s+off\b", re.IGNORECASE), "bad_count"),
    (re.compile(r"(\d+(?:\.\d+)?)\s+good control\b", re.IGNORECASE), "good_count"),
    (re.compile(r"(\d+(?:\.\d+)?)\s+poor control\b", re.IGNORECASE), "bad_count"),
)
_SMALL_PATIENT_COUNT = 100


def _leaks_hidden_count(text: str) -> bool:
    """A task or close-out count. A number used as a gap, in points, stays."""
    if not _COUNT_TOPIC.search(text):
        return False
    hits = list(re.finditer(r"(?<![\d.])(\d+(?:\.\d+)?)(?!\d)", text))
    return any(
        not re.search(r"\b(gap|points|worse)\b", text[max(0, hit.start() - 16): hit.end() + 20], re.IGNORECASE)
        for hit in hits
    )


def _denies_visible_data(sentence: str, context: dict[str, Any]) -> bool:
    """True when a sentence says a figure that is on the page is missing."""
    if _DENIES_VISIBLE.search(sentence) is not None:
        hidden = int((context.get("chart") or {}).get("hidden_bars") or 0)
        if hidden and not re.search(
            r"\b(total|totals|location|locations|week|places|centers|counties|contracts|data)\b",
            sentence,
            re.IGNORECASE,
        ):
            return False
        return True
    if int(context.get("week") or 1) < 2:
        return False
    return bool(_DENIES_PARAPHRASE.search(sentence) and _DENIAL_TOPIC.search(sentence))


def _figures_outside_names(question: str, names: list[str]) -> list[float]:
    """Digits in a bar name, such as Clinic 00, are not a gap claim."""
    text = str(question or "")
    for name in sorted({str(name).strip() for name in names if str(name).strip()}, key=len, reverse=True):
        text = re.sub(re.escape(name), " ", text, flags=re.IGNORECASE)
    return [float(item) for item in re.findall(r"\d+(?:\.\d+)?", text)]


def _context_bars(context: dict[str, Any]) -> list[dict[str, Any]]:
    bars: list[dict[str, Any]] = []
    seen: set[str] = set()
    sources = list((context.get("chart") or {}).get("bars") or []) + list(context.get("table") or [])
    for bar in sources:
        name = str(bar.get("name") or "").strip()
        key = name.casefold()
        if len(name) < 2 or key in seen:
            continue
        seen.add(key)
        bars.append(bar)
    return bars


def _misstates_named_bar(sentence: str, context: dict[str, Any]) -> bool:
    """A patient figure named with a bar has to match that bar, not some other bar."""
    spans: list[tuple[int, dict[str, Any]]] = []
    lowered = sentence.casefold()
    for bar in _context_bars(context):
        name = str(bar.get("name") or "").strip()
        start = lowered.find(name.casefold())
        if start >= 0:
            spans.append((start, bar))
    if not spans:
        return False
    spans.sort(key=lambda item: item[0])
    for pattern, field in _PATIENT_FIGURES:
        for match in pattern.finditer(sentence):
            earlier = [bar for start, bar in spans if start < match.start()]
            bar = earlier[-1] if earlier else (spans[0][1] if len(spans) == 1 else None)
            if bar is None:
                continue
            expected = bar.get(field)
            if expected is None:
                continue
            if abs(float(match.group(1)) - float(expected)) > 0.05:
                return True
    return False


def _kept_model_text(
    text: str,
    context: dict[str, Any],
    facts: dict[str, Any],
    prompt: str,
    *,
    revealed: bool,
    hide_count: bool = False,
) -> tuple[str, bool]:
    """Drop sentences that invent a number, name the hidden bar, or state a hidden count. Keep the rest."""
    kept: list[str] = []
    invented_dropped = False
    for sentence in _sentences(text):
        checked = _for_figure_check(sentence)
        invented = _misstates_named_bar(checked or sentence, context)
        if _adds_number_word(sentence, prompt) and not _spelled_numbers_on_page(sentence, context, prompt):
            invented = True
        if re.search(r"\d", checked):
            invented = invented or not _reply_figures(checked, context, prompt).ok
        hidden = (not revealed and _leaks_finding(sentence, facts)) or (hide_count and _leaks_hidden_count(sentence))
        denies = _denies_visible_data(sentence, context)
        if invented or hidden or denies:
            invented_dropped = invented_dropped or bool(invented)
            continue
        kept.append(sentence)
    return " ".join(kept), invented_dropped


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
    week_number = int(week)
    if week_number == 2:
        order, limit = "volume", CHART_LIMIT
    elif week_number >= 3:
        order, limit = "none", 0
    else:
        order, limit = "gap", CHART_LIMIT
    context = page_context(
        facts,
        rows,
        revealed=revealed,
        table_rows=table_rows,
        state=state,
        search=search,
        limit=limit,
        hide_worst=False,
        order=order,
    )
    context["week"] = week_number
    if week_number == 2:
        from care_ops_agent.public.analysis import state_severity

        national = facts.get("national_rate")
        if national is None and facts.get("national_percent") is not None:
            national = float(facts["national_percent"]) / 100.0
        context["severity"] = state_severity(
            rows or [],
            direction=str(facts.get("direction") or "lower_better"),
            national=None if national is None else float(national),
        )
        context["workbook_rows"] = min(
            CHART_LIMIT,
            sum(1 for row in (rows or []) if row.get("gap_pp") is not None),
        )
        if revealed:
            context["open_tasks"] = int(facts.get("open_tasks") or 0)
    if week_number == 3:
        from care_ops_agent.public.analysis import attribute_effects

        context["associations"] = attribute_effects(rows or [], state=state)[:8]
        context["national_associations"] = attribute_effects(rows or [])[:8]
        context["association_note"] = "These are associations, not causes."
    if week_number == 4 and facts.get("tableau_linked") is not None:
        context["tableau_linked"] = int(facts.get("tableau_linked") or 0)
    if week_number >= 5 and revealed:
        context["open_tasks"] = int(facts.get("open_tasks") or 0)
    if week_number >= 5 and not revealed:
        context["plan_note"] = (
            "The task count is hidden. Do not say how many tasks are open or how many Resolve closes."
        )
    raw = str(question or "")
    if len(raw) > MAX_QUESTION_CHARS:
        answer = _fallback_answer("", context, revealed=revealed)
        return _grounded(answer, context, reason=LONG_QUESTION_NOTE)
    asked = raw.strip()
    if week_number == 2 and _asks_about_state(asked):
        context["state_only"] = True
        context["chart"] = {"n_bars": 0, "x_axis": "", "y_axis": None, "bars": [], "hidden_bars": 0}
        context["table"] = []
    names = [str(row.get("entity_name") or "") for row in (rows or [])]
    names.extend(str(bar.get("name") or "") for bar in (context.get("chart") or {}).get("bars") or [])
    context["question_numbers"] = _figures_outside_names(asked, names)
    _attach_stats(context)
    if week_number >= 2 and "not connected" in asked.lower():
        return _grounded(_connection_answer(), context, reason=CONNECTION_STATUS)
    answer = _fallback_answer(asked, context, revealed=revealed)
    _system, payload, _size = build_model_prompt(asked, context)
    model = ask_model(_system, payload, context)
    if model is None:
        return _grounded(answer, context, reason=NOT_CONFIGURED)
    text = _strip_internal(str(model.get("text") or ""))
    if model.get("backend") != "groq":
        return _grounded(answer, context, reason=model.get("fallback_reason"))
    on_page = str(facts.get("worst_name") or "").strip().lower() in {
        str(bar.get("name") or "").strip().lower()
        for bar in (context.get("chart") or {}).get("bars") or []
    }
    hide_count = (week_number >= 5 and not revealed) or "open_tasks" not in context
    kept, invented_dropped = _kept_model_text(
        text,
        context,
        facts,
        payload,
        revealed=revealed or on_page,
        hide_count=hide_count,
    )
    if not kept:
        reason = str(model.get("fallback_reason") or "") or "The hosted model changed a number."
        sentences = _sentences(text)
        if hide_count and text and _leaks_hidden_count(text):
            reason = "The hosted model named a hidden place."
        elif sentences and all(_denies_visible_data(sentence, context) for sentence in sentences):
            reason = "The hosted model skipped the figures on this page."
        return _grounded(answer, context, reason=reason)
    checked = _reply_figures(kept, context, payload)
    return {
        "text": kept,
        "backend": "groq",
        "fidelity": checked.to_dict(),
        "fallback_reason": PARTIAL_FIGURE if invented_dropped else None,
    }


def agent_caption(result: dict[str, Any]) -> str:
    """Honest line under the reply. It never names a secret."""
    reason = str(result.get("fallback_reason") or "")
    if result.get("backend") == "groq" and not reason:
        return "The hosted model wrote this. Numbers checked against the source data."
    if reason == "The hosted model skipped the figures on this page.":
        return (
            "The hosted model skipped the figures on this page, so this answer uses them. "
            "Numbers checked against the source data."
        )
    if reason == PARTIAL_FIGURE:
        return "A figure that was not on the page was left out. The rest is the hosted model's answer."
    if reason == CONNECTION_STATUS:
        return CONNECTION_STATUS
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
