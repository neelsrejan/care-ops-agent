"""Four-week story. The page reads this table. It does not invent a fifth week."""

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
        "The rows are public counts and published percents. Python divides and compares them.",
        "Show me the gaps",
        "Next: Diagnose",
        (
            ("Comparator", "The national rate this page compares every row with."),
            ("Gap", "How many percentage points worse a row is than that national rate."),
            ("Health center", "A clinic that reports counts to HRSA. The page uses those published counts."),
        ),
    ),
    Week(
        2,
        "Decide where to look",
        "The longest bar is the widest gap. A PDSA cycle starts by naming that place, "
        "then checks whether the gap is real care or a thin count.",
        "Show me who is furthest behind",
        "Next: Do the work",
        (
            ("PDSA", "Plan, do, study, act. Four steps for trying a change and checking the result."),
            ("Percentage points", "The gap on a 0 to 100 scale, not a new rate."),
        ),
    ),
    Week(
        3,
        "Do the work",
        "The review list can go to Asana and Salesforce when those accounts are connected. "
        "The spreadsheet is built here from the same rows. No sample tasks are filled in.",
        "Show me the work products",
        "Next: Close out",
        (
            ("Asana", "The task list for this review. A connected account gets a real task."),
            ("Salesforce", "The customer system. A connected Developer Edition org gets a real task."),
        ),
    ),
    Week(
        4,
        "Close the loop",
        "Look at the public dashboard, then close only the records this visit opened. "
        "The owner's seed list is left alone.",
        "Show me the close-out",
        "",
        (
            ("Resolve", "Close the tasks this visit opened. The owner's original list stays as it is."),
            ("Tableau Public", "A published chart. The page links to it when the address is set."),
        ),
    ),
)


def week_by_number(number: int) -> Week:
    for week in WEEKS:
        if week.number == number:
            return week
    raise KeyError(number)
