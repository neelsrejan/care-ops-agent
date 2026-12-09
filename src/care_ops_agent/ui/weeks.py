"""Five-week story. The page reads this table."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Week:
    number: int
    title: str
    intro: str
    show_label: str
    next_label: str
    gloss: tuple[tuple[str, str], ...]


WEEKS: tuple[Week, ...] = (
    Week(
        1,
        "Find the gaps",
        "A health plan wants to know where care looks worse than the country. "
        "The chart is the 15 widest gaps against the national rate.",
        "Show me the gaps",
        "Next: Rank patients",
        (
            ("National rate", "The country-wide rate this page compares every row with."),
            ("Gap", "How many percentage points worse a row is than that national rate."),
            ("Health center", "A clinic that reports counts to HRSA. The page uses those published counts."),
        ),
    ),
    Week(
        2,
        "Rank the patients",
        "This week ranks up to 15 places by how many patients are in poor control, "
        "then ranks states by a gap that accounts for patient count. "
        "The review list can go to Asana and Salesforce when those accounts are connected.",
        "Show me the patient ranking",
        "Next: Compare attributes",
        (
            ("Poor control", "Patients on the worse side of this measure."),
            ("Severity", "How far a state's rate sits from the national rate after a small state is pulled toward that rate."),
            ("Asana", "The board for this review. A new task starts in Problem Identified."),
            ("Salesforce", "The customer system. A connected org gets a real task."),
        ),
    ),
    Week(
        3,
        "Compare attributes",
        "Choose all US, or one state. The table shows which center attribute lines up with "
        "the wider gaps: race and ethnicity, age, income, payer, staffing, or rural and urban. "
        "The ranking is an association. It is not a cause.",
        "Show me the associations",
        "Next: Open Tableau",
        (
            ("Association", "A weighted link between an attribute and the gap. It does not say the attribute caused the gap."),
            ("Rural", "The share of sites whose service area is rural. Location type is permanent, seasonal, or mobile."),
        ),
    ),
    Week(
        4,
        "Publish in Tableau",
        "Download the extract, then publish it on Tableau Public. "
        "A linked dashboard opens on this page.",
        "Show me the dashboard",
        "Next: Close out",
        (
            ("Extract", "One row per center and one row per state, with the attributes used as filters."),
            ("Tableau Public", "The published chart. The page links to it when the address is set."),
        ),
    ),
    Week(
        5,
        "Close the loop",
        "Close only the records this visit opened. The owner's seed list is left alone.",
        "Show me the close-out",
        "",
        (
            ("Resolve", "Close the tasks this visit opened. The owner's original list stays as it is."),
        ),
    ),
)


def week_by_number(number: int) -> Week:
    for week in WEEKS:
        if week.number == number:
            return week
    raise KeyError(number)
