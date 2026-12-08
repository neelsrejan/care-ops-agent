"""Gloss that sits beside a term. It does not replace a number or a name."""

from __future__ import annotations

import re

_GLOSS = (
    (re.compile(r"\bcomparator\b", re.I), "the national rate"),
    (re.compile(r"\bPDSA\b"), "plan, do, study, act"),
    (re.compile(r"\bHEDIS-style\b", re.I), "a simplified quality measure, not a certified HEDIS rate"),
)

_HIDDEN = re.compile(r"(://|traceback|/home/|/opt/|/agent/|/var/|/tmp/|\w+Error:)", re.I)


def gloss_text(text: str) -> str:
    """Insert a parenthetical meaning the first time a term appears.

    Digits in the original sentence stay. The gloss is added, not substituted
    for a figure.
    """
    updated = str(text or "")
    for pattern, meaning in _GLOSS:
        if pattern.search(updated) is None:
            continue
        if meaning.casefold() in updated.casefold():
            continue
        updated = pattern.sub(lambda match, meaning=meaning: f"{match.group(0)} ({meaning})", updated, count=1)
    return updated


def visitor_unavailable(system: str, done: str = "created") -> str:
    """What a visitor sees when a system is not connected. No secret names."""
    return f"{system} isn't connected in this demo, so no task was {done}."


def visitor_connections_note() -> str:
    return (
        "Asana, Salesforce, and Tableau Public aren't fully connected in this demo. "
        "Nothing was synced."
    )


def tableau_unlinked_message() -> str:
    return (
        "Download the extract on this page. "
        "When a Tableau Public chart is linked, it opens here."
    )


def carried_forward(
    name: str,
    state: str,
    rate_percent: str,
    gap_pp: int | float,
    good: int | float | None,
    bad: int | float | None,
    locations: int,
    with_rate: int,
) -> str:
    """Week 1's widest gap, still on the week 2 page, with the patient counts."""
    where = f" in {state}" if str(state or "").strip() else ""
    counts = ""
    if good is not None and bad is not None:
        counts = f", {bad} poor control (patients) and {good} good control (patients)"
    place = "location" if int(locations) == 1 else "locations"
    rate_verb = "has" if int(with_rate) == 1 else "have"
    return (
        f"Carried forward from week 1: {name}{where} is still the widest gap"
        f"{counts}, at {rate_percent} percent, {gap_pp} points worse than the national rate. "
        f"This file has {locations} {place}, and {with_rate} {rate_verb} a rate."
    )


def volume_insight(
    gap_name: str,
    volume_name: str,
    volume_bad: int | float | None,
    volume_rate: str,
) -> str:
    """Week 3 ranks people, which is a different question from week 1's percentage."""
    if not volume_name or volume_bad is None:
        return (
            "What's new: this week turns the widest gaps into a work list. "
            "The spreadsheet is the list of places to open."
        )
    if gap_name == volume_name:
        return (
            f"What's new: {volume_name} is both the widest percentage gap and the place "
            f"with the most patients in poor control, {volume_bad} patients at {volume_rate} percent. "
            "Week 1 ranked the percentage. This week ranks the people."
        )
    return (
        f"What's new: week 1 ranked {gap_name} first by percentage points. "
        f"The most patients in poor control are at {volume_name}: {volume_bad} patients "
        f"at {volume_rate} percent. The widest gap is not the largest caseload."
    )


def work_products_sentence(row_count: int) -> str:
    count = int(row_count)
    gaps = "gap" if count == 1 else "gaps"
    return (
        f"Work products for this visit: the review spreadsheet has the {count} widest {gaps}, "
        "with the rate and the patient counts. Asana and Salesforce tasks opened here "
        "are listed with that spreadsheet."
    )


def closeout_sentence(summary: str) -> str:
    text = str(summary or "").strip()
    if not text:
        text = "No tasks from this visit were closed. The owner's original list was left as it is."
    return f"Close-out. {text} Back to week 1."


def visitor_data_message() -> str:
    """What a visitor sees when the rates do not load. No setup names."""
    return "The rates did not load. Try the page again, or come back later."


def owner_setup_caption() -> str:
    return (
        "This sign-in is for the owner. Setup steps are in the repository README. "
        "Secret names are not listed on this page."
    )


def visitor_count_note(measure_id: str) -> str:
    """Plain stand-in for the HRSA field-code note. Empty when the file already has a percent."""
    if measure_id == "diabetes_poor_control":
        return (
            "The public file gives counts, not a published percent, so the rate is "
            "computed as the poor-control count divided by the diabetes patient count."
        )
    if measure_id == "bp_control":
        return (
            "The public file gives counts, not a published percent, so the rate is "
            "the number of patients under control divided by the number with high blood pressure."
        )
    return ""


def column_titles(source_id: str, measure_id: str) -> dict[str, str]:
    id_label = "Health center ID"
    numerator, denominator = "Count in the measure", "People in the measure"
    if source_id == "cms_stars":
        id_label = "Contract ID"
    elif source_id == "cdc_places":
        id_label = "County ID"
    if measure_id == "diabetes_poor_control":
        numerator, denominator = "Poor-control patients", "Diabetes patients"
    elif measure_id == "bp_control" and source_id == "hrsa_uds":
        numerator, denominator = "Patients under control", "Patients with high blood pressure"
    elif measure_id == "breast_cancer_screening" and source_id == "hrsa_uds":
        numerator, denominator = "Women screened", "Women in the measure"
    return {
        "name": "Name",
        "id": id_label,
        "state": "State",
        "rate_percent": "Rate (%)",
        "gap_pp": "Gap vs national rate (points)",
        "numerator": numerator,
        "denominator": denominator,
    }


def chart_label(name: str, state: str) -> str:
    """Full name, wrapped. The state is a last line only when the name does not already end with it."""
    words = str(name or "Unnamed").split() or ["Unnamed"]
    lines: list[str] = []
    current = ""
    for word in words:
        trial = f"{current} {word}".strip()
        if current and len(trial) > 36:
            lines.append(current)
            current = word
        else:
            current = trial
    if current:
        lines.append(current)
    state_text = str(state or "").strip()
    if state_text and words[-1].casefold() != state_text.casefold():
        lines.append(state_text)
    return "\n".join(lines)


def group_large_counts(text: str) -> str:
    """Show large whole counts with separators. Years and percents stay as written."""

    def replace(match: re.Match[str]) -> str:
        raw = match.group(0)
        if "." in raw or len(raw) < 5:
            return raw
        return f"{int(raw):,}"

    return re.sub(r"\d+(?:\.\d+)?", replace, str(text or ""))


def opened_task_message(system: str) -> str:
    """Visitor sentence after a task is created. The record id stays in session state."""
    return f"A task is open in {system} for this visit."


def closed_sentence(systems: list[str]) -> str:
    """Name the kinds that were closed. Owner seeds are named as left alone."""
    counts: dict[str, int] = {}
    for system in systems:
        counts[system] = counts.get(system, 0) + 1
    parts = []
    asana = counts.get("asana", 0)
    salesforce = counts.get("salesforce", 0)
    if asana == 1:
        parts.append("the Asana task you created")
    elif asana:
        parts.append(f"{asana} Asana tasks you created")
    if salesforce == 1:
        parts.append("the Salesforce task you created")
    elif salesforce:
        parts.append(f"{salesforce} Salesforce tasks you created")
    other = sum(count for key, count in counts.items() if key not in {"asana", "salesforce"})
    if other:
        parts.append(f"{other} other records from this visit")
    if not parts:
        return "No tasks from this visit were closed. The owner's original list was left as it is."
    if len(parts) == 1:
        closed = parts[0]
    else:
        closed = ", ".join(parts[:-1]) + " and " + parts[-1]
    return f"Closed {closed}. The owner's original list was left as it is."


def safe_prose(text: str) -> str:
    """Drop a sentence that carries a server path or a traceback."""
    kept = []
    for sentence in re.split(r"(?<=[.!?])\s+", str(text or "").strip()):
        if sentence and _HIDDEN.search(sentence) is None:
            kept.append(sentence)
    return " ".join(kept).strip()
