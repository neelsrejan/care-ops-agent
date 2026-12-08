"""Flat CSV extracts for Tableau Public.

A .hyper file is created inside Tableau Desktop (Extract, Create) from these
CSVs. This repo does not ship a Tableau binary, and it does not call Tableau
Public. Every column is a scalar so the extract does not need a JSON parse.
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

import pandas as pd

from care_ops_agent.nodes.triage import _rate


def _write(path: Path, rows: list[dict[str, Any]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("")
        return path
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return path


def public_gap_extract(rows: list[dict[str, Any]], *, measure: str, direction: str) -> str:
    """CSV a Tableau Public workbook can chart. One scalar per cell, from the page rows."""
    from care_ops_agent.public.walkthrough import split_counts

    header = (
        "name,state,rate_percent,gap_points,patients_on_measure,"
        "patients_off_measure,patients_in_measure,measure"
    )
    lines = [header]
    for row in rows:
        if row.get("gap_pp") is None and row.get("rate") is None:
            continue
        rate = row.get("rate")
        percent = "" if rate is None else f"{float(rate) * 100:.1f}"
        gap = "" if row.get("gap_pp") is None else f"{float(row['gap_pp']):.1f}"
        good, bad = split_counts(row.get("numerator"), row.get("denominator"), direction)
        denominator = row.get("denominator")
        den = "" if denominator is None else str(int(float(denominator)))
        name = str(row.get("entity_name") or row.get("name") or "").replace('"', "'")
        state = str(row.get("state") or "").replace('"', "'")
        measure_name = str(measure or "").replace('"', "'")
        lines.append(
            f'"{name}","{state}",{percent},{gap},{"" if good is None else good},'
            f'{"" if bad is None else bad},{den},"{measure_name}"'
        )
    return "\n".join(lines) + "\n"


_ATTRIBUTE_COLUMNS = (
    "pct_uninsured",
    "pct_medicaid",
    "pct_medicare",
    "pct_private",
    "pct_below_100_fpl",
    "pct_under_18",
    "pct_18_to_64",
    "pct_65_plus",
    "pct_hispanic",
    "pct_black",
    "pct_white",
    "pct_asian",
    "pct_aian",
    "pct_nhpi",
    "pct_rural",
    "ftes_per_1000",
    "cost_per_patient",
    "open_edits",
)


def public_walkthrough_extract(
    rows: list[dict[str, Any]],
    *,
    measure: str,
    direction: str,
    comparator: float | None = None,
) -> str:
    """Center rows and state rows for a Tableau Public filled map.

    There is no latitude in the UDS file. The state abbreviation is the map field.
    """
    import io

    from care_ops_agent.public.analysis import state_severity
    from care_ops_agent.public.walkthrough import split_counts

    header = [
        "level", "name", "state", "gap_issue", "severity", "rate_percent", "gap_points",
        "patients_poor", "patients_good", "patients", "measure", *_ATTRIBUTE_COLUMNS,
    ]
    effects = {
        item["state"]: item["effect"]
        for item in state_severity(rows, direction=direction, national=comparator)
    }
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=header, lineterminator="\n")
    writer.writeheader()

    def emit(record: dict[str, Any]) -> None:
        writer.writerow({key: "" if record.get(key) is None else record.get(key) for key in header})

    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        if row.get("gap_pp") is None and row.get("rate") is None:
            continue
        rate = row.get("rate")
        good, bad = split_counts(row.get("numerator"), row.get("denominator"), direction)
        denominator = row.get("denominator")
        state = str(row.get("state") or "")
        attrs = row.get("attributes") or {}
        record = {
            "level": "center",
            "name": str(row.get("entity_name") or row.get("name") or ""),
            "state": state,
            "gap_issue": measure,
            "severity": effects.get(state, ""),
            "rate_percent": None if rate is None else round(float(rate) * 100.0, 1),
            "gap_points": None if row.get("gap_pp") is None else round(float(row["gap_pp"]), 1),
            "patients_poor": bad,
            "patients_good": good,
            "patients": None if denominator is None else int(float(denominator)),
            "measure": measure,
        }
        for key in _ATTRIBUTE_COLUMNS:
            record[key] = attrs.get(key, "")
        emit(record)
        grouped.setdefault(state, []).append(row)
    for state, members in sorted(grouped.items()):
        numerator = sum(
            float(row["numerator"]) for row in members
            if row.get("numerator") is not None and row.get("denominator")
        )
        denominator = sum(float(row["denominator"]) for row in members if row.get("denominator"))
        rate = None if not denominator else round(100.0 * numerator / denominator, 1)
        gap = None
        if rate is not None and comparator is not None:
            signed = (comparator - rate / 100.0) if direction == "higher_better" else (rate / 100.0 - comparator)
            gap = round(signed * 100.0, 1)
        emit({
            "level": "state",
            "name": state,
            "state": state,
            "gap_issue": measure,
            "severity": effects.get(state, ""),
            "rate_percent": rate,
            "gap_points": gap,
            "patients": int(denominator) if denominator else None,
            "measure": measure,
        })
    return out.getvalue()


def care_gap_weekly(results: pd.DataFrame) -> list[dict[str, Any]]:
    rows = []
    grouped = results.groupby(["week", "partner_id", "clinic", "measure"], sort=True)
    for (week, partner_id, clinic, measure), sub in grouped:
        rate = _rate(sub)
        rows.append({
            "label": "SYNTHETIC",
            "week": int(week),
            "partner_id": partner_id,
            "clinic": clinic,
            "measure": measure,
            "visits": rate["visits"],
            "recorded": rate["recorded"],
            "met": rate["met"],
            "met_rate": round(rate["met_rate"], 4),
            "missing_share": round(rate["missing_share"], 4),
        })
    return rows


def pipeline_extract(ready: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for row in ready:
        gaps = row.get("open_gaps_by_measure") or {}
        if not gaps:
            gaps = {"": 0}
        for measure, count in gaps.items():
            rows.append({
                "label": "SYNTHETIC",
                "account_id": row["AccountId"],
                "stage": row["StageName"],
                "days_in_stage": row["days_in_stage"],
                "stalled": bool(row["stalled"]),
                "outreach_ready": bool(row["outreach_ready"]),
                "measure": measure,
                "open_gaps": int(count),
            })
    return rows


def pdsa_extract(cycles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for cycle in cycles:
        rows.append({
            "label": "SYNTHETIC",
            "week": cycle["week"],
            "act": cycle["act"],
            "flag_count": cycle["flag_count"],
            "focus": cycle["focus"],
            "plan": cycle["plan"],
            "do": cycle["do"],
            "study": cycle["study"],
        })
    return rows


def budget_extract(burn: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "label": "SYNTHETIC",
            "week": row["week"],
            "role": row["role"],
            "hours": row["hours"],
            "cost": row["cost"],
            "cumulative_cost": row["cumulative_cost"],
        }
        for row in burn
    ]


def write_extracts(folder: Path, frames: dict[str, list[dict[str, Any]]]) -> list[Path]:
    paths = []
    for name, rows in frames.items():
        paths.append(_write(folder / f"{name}.csv", rows))
    return paths
