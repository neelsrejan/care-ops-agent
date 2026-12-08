"""Extra HRSA UDS sheets, joined on BHCMISID, rolled up to one row per center.

Only the base tables are read. HP, RPH, and MSAW variants are ignored.
Shares are derived here. Rates for the care-gap measure stay in ``parse_hrsa_xlsx``.
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any

from care_ops_agent.public.parse import bhcmis_id, parse_count

# Base sheets only. The HP/RPH/MSAW copies are a different population.
BASE_SHEETS = (
    "Table3A",
    "Table3B",
    "Table4",
    "Table5",
    "Workforce",
    "HealthCenterSiteInfo",
    "HealthCenterZipCodes",
    "Table7Clinicalmeasures",
    "Table8A",
    "Table9D",
    "Table9E",
    "HITInformation",
    "Edits",
)

_CLOSED_EDITS = {"satisfied", "closed", "resolved"}


def _share(part: float | None, whole: float | None) -> float | None:
    if part is None or whole is None or whole <= 0:
        return None
    return round(100.0 * float(part) / float(whole), 1)


def _cell(record: dict[str, Any], code: str) -> float | None:
    return parse_count(record.get(code))


def _add(record: dict[str, Any], *codes: str) -> float | None:
    total = 0.0
    seen = False
    for code in codes:
        value = _cell(record, code)
        if value is None:
            continue
        total += value
        seen = True
    return total if seen else None


def _records(path: Path, sheet: str, columns: list[str] | None = None) -> list[dict[str, Any]]:
    import pandas as pd

    frame = pd.read_excel(path, sheet_name=sheet, dtype=str, usecols=columns)
    return frame.to_dict("records")


def _by_center(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for record in rows:
        identifier = bhcmis_id(record.get("BHCMISID"))
        if identifier:
            found[identifier] = record
    return found


def parse_uiid(path: Path) -> dict[str, dict[str, str]]:
    """Map a T-code to the row and column titles on UIIDInfo."""
    titles: dict[str, dict[str, str]] = {}
    for record in _records(path, "UIIDInfo"):
        code = str(record.get("UIID") or "").strip()
        if not code:
            continue
        titles[code] = {
            "table": str(record.get("TableName") or "").strip(),
            "row": str(record.get("RowTitle") or "").strip(),
            "column": str(record.get("ColumnTitle") or "").strip(),
        }
    return titles


def _age_bands(record: dict[str, Any]) -> dict[str, float | None]:
    def band(start: int, end: int) -> float | None:
        codes = []
        for line in range(start, end + 1):
            codes.append(f"T3a_L{line}_Ca")
            codes.append(f"T3a_L{line}_Cb")
        return _add(record, *codes)

    total = _add(record, "T3a_L39_Ca", "T3a_L39_Cb") or band(1, 38)
    under = band(1, 18)
    mid = band(19, 33)
    older = band(34, 38)
    return {
        "patients": None if total is None else int(round(total)),
        "pct_under_18": _share(under, total),
        "pct_18_to_64": _share(mid, total),
        "pct_65_plus": _share(older, total),
    }


def _race(record: dict[str, Any]) -> dict[str, float | None]:
    total = _cell(record, "T3b_L8_Cd")
    hispanic = _cell(record, "T3b_L8_Ca")
    groups = {
        "pct_asian": "T3b_L1_Cd",
        "pct_nhpi": "T3b_L2_Cd",
        "pct_black": "T3b_L3_Cd",
        "pct_aian": "T3b_L4_Cd",
        "pct_white": "T3b_L5_Cd",
        "pct_multiracial": "T3b_L6_Cd",
    }
    out: dict[str, float | None] = {"pct_hispanic": _share(hispanic, total)}
    for key, code in groups.items():
        out[key] = _share(_cell(record, code), total)
    language = _cell(record, "T3b_L12_Ca")
    out["pct_limited_english"] = _share(language, total)
    return out


def _payers(record: dict[str, Any]) -> dict[str, float | None]:
    income_total = _cell(record, "T4_L6_Ca")
    below = _cell(record, "T4_L1_Ca")
    patients = _add(record, "T4_L12_Ca", "T4_L12_Cb")
    return {
        "pct_below_100_fpl": _share(below, income_total),
        "pct_uninsured": _share(_add(record, "T4_L7_Ca", "T4_L7_Cb"), patients),
        "pct_medicaid": _share(_add(record, "T4_L8_Ca", "T4_L8_Cb"), patients),
        "pct_medicare": _share(_add(record, "T4_L9_Ca", "T4_L9_Cb"), patients),
        "pct_private": _share(_add(record, "T4_L11_Ca", "T4_L11_Cb"), patients),
        "insurance_patients": None if patients is None else int(round(patients)),
    }


def _staff(record: dict[str, Any], patients: float | None) -> dict[str, float | None]:
    fte = _cell(record, "T5_L34_Ca")
    visits = _add(record, "T5_L34_Cb", "T5_L34_Cb2")
    per_thousand = None
    if fte is not None and patients and patients > 0:
        per_thousand = round(fte / patients * 1000.0, 2)
    return {
        "ftes": None if fte is None else round(fte, 2),
        "visits": None if visits is None else int(round(visits)),
        "ftes_per_1000": per_thousand,
    }


def _sites(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in rows:
        identifier = bhcmis_id(record.get("BHCMISID"))
        if identifier:
            grouped[identifier].append(record)
    out: dict[str, dict[str, Any]] = {}
    for identifier, sites in grouped.items():
        classified = [
            str(site.get("ServiceAreaPopulation") or "").strip().lower()
            for site in sites
            if str(site.get("ServiceAreaPopulation") or "").strip().lower() in {"rural", "urban"}
        ]
        rural = sum(1 for value in classified if value == "rural")
        hours = [parse_count(site.get("TotalWeeklyHoursOfOperation")) for site in sites]
        hours = [value for value in hours if value is not None]
        types = [str(site.get("LocationType") or "").strip() for site in sites if site.get("LocationType")]
        settings = [str(site.get("LocationSetting") or "").strip() for site in sites if site.get("LocationSetting")]
        out[identifier] = {
            "sites": len(sites),
            "pct_rural": _share(float(rural), float(len(classified)) if classified else None),
            "weekly_hours": None if not hours else round(sum(hours) / len(hours), 1),
            "location_type": max(set(types), key=types.count) if types else "",
            "location_setting": max(set(settings), key=settings.count) if settings else "",
        }
    return out


def _zips(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in rows:
        identifier = bhcmis_id(record.get("BHCMISID"))
        if identifier:
            grouped[identifier].append(record)
    out = {}
    for identifier, codes in grouped.items():
        out[identifier] = {
            "zip_count": len(codes),
            "zip_uninsured": _sum_field(codes, "None_UninsuredPatients"),
            "zip_medicaid": _sum_field(codes, "Medicaid_CHIP_OtherPublicPatients"),
            "zip_medicare": _sum_field(codes, "MedicarePatients"),
            "zip_private": _sum_field(codes, "PrivatePatients"),
        }
    return out


def _sum_field(rows: list[dict[str, Any]], key: str) -> int | None:
    values = [parse_count(row.get(key)) for row in rows]
    values = [value for value in values if value is not None]
    if not values:
        return None
    return int(round(sum(values)))


def _clinical(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in rows:
        identifier = bhcmis_id(record.get("BHCMISID"))
        if identifier:
            grouped[identifier].append(record)
    out = {}
    for identifier, records in grouped.items():
        diabetes = _worst_percent(records, "%ofPatientswithHbA1c>9%", higher_is_worse=True)
        pressure = _worst_percent(records, "%ofPatientswithControlledBloodPressure", higher_is_worse=False)
        out[identifier] = {
            "diabetes_worst_race": diabetes[0],
            "diabetes_worst_pct": diabetes[1],
            "bp_worst_race": pressure[0],
            "bp_worst_pct": pressure[1],
        }
    return out


def _worst_percent(rows: list[dict[str, Any]], column: str, *, higher_is_worse: bool) -> tuple[str, float | None]:
    best: tuple[str, float] | None = None
    for record in rows:
        value = parse_count(record.get(column))
        race = str(record.get("Race") or "").strip()
        if value is None or not race or race.lower().startswith("total"):
            continue
        if best is None:
            best = (race, value)
            continue
        if higher_is_worse and value > best[1]:
            best = (race, value)
        if not higher_is_worse and value < best[1]:
            best = (race, value)
    if best is None:
        return "", None
    return best[0], round(best[1], 1)


def _edits(rows: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for record in rows:
        identifier = bhcmis_id(record.get("BHCMISID"))
        if not identifier:
            continue
        status = str(record.get("EditStatus") or "").strip().lower()
        if status not in _CLOSED_EDITS:
            counts[identifier] += 1
    return counts


def parse_hrsa_attributes(path: Path) -> dict[str, dict[str, Any]]:
    """One tidy attribute row per health center, keyed by BHCMISID."""
    info = _by_center(_records(path, "HealthCenterInfo", ["BHCMISID", "GrantNumber"]))
    ages = _by_center(_records(path, "Table3A"))
    races = _by_center(_records(path, "Table3B"))
    payers = _by_center(_records(path, "Table4"))
    staff = _by_center(_records(path, "Table5"))
    costs = _by_center(_records(path, "Table8A", ["BHCMISID", "T8a_L17_Cc"]))
    charges = _by_center(_records(path, "Table9D", ["BHCMISID", "T9d_L14_Cb"]))
    revenue = _by_center(_records(path, "Table9E", ["BHCMISID", "T9e_L11_Ca"]))
    hit = _by_center(_records(path, "HITInformation", ["BHCMISID", "Tehr_L1_Ca", "Tehr_L1a2_Ca"]))
    sites = _sites(_records(
        path, "HealthCenterSiteInfo",
        ["BHCMISID", "ServiceAreaPopulation", "LocationType", "LocationSetting", "TotalWeeklyHoursOfOperation"],
    ))
    zips = _zips(_records(
        path, "HealthCenterZipCodes",
        [
            "BHCMISID", "None_UninsuredPatients", "Medicaid_CHIP_OtherPublicPatients",
            "MedicarePatients", "PrivatePatients",
        ],
    ))
    clinical = _clinical(_records(
        path, "Table7Clinicalmeasures",
        ["BHCMISID", "Race", "%ofPatientswithHbA1c>9%", "%ofPatientswithControlledBloodPressure"],
    ))
    edits = _edits(_records(path, "Edits", ["BHCMISID", "EditStatus"]))
    workforce = _by_center(_records(path, "Workforce", ["BHCMISID", "Twfc_L1_Ca"]))

    identifiers = set(info) | set(ages) | set(payers)
    attributes: dict[str, dict[str, Any]] = {}
    for identifier in identifiers:
        age = _age_bands(ages.get(identifier, {}))
        patients = age.get("patients")
        cost = _cell(costs.get(identifier, {}), "T8a_L17_Cc")
        row: dict[str, Any] = {
            "bhcmis_id": identifier,
            "grant_number": str((info.get(identifier) or {}).get("GrantNumber") or "").strip(),
            **age,
            **_race(races.get(identifier, {})),
            **_payers(payers.get(identifier, {})),
            **_staff(staff.get(identifier, {}), float(patients) if patients else None),
            **sites.get(identifier, {}),
            **zips.get(identifier, {}),
            **clinical.get(identifier, {}),
            "cost_per_patient": None if cost is None or not patients else round(cost / float(patients), 2),
            "patient_revenue": _cell(charges.get(identifier, {}), "T9d_L14_Cb"),
            "total_revenue": _cell(revenue.get(identifier, {}), "T9e_L11_Ca"),
            "ehr_in_use": str((hit.get(identifier) or {}).get("Tehr_L1_Ca") or "").strip(),
            "ehr_product": str((hit.get(identifier) or {}).get("Tehr_L1a2_Ca") or "").strip(),
            "workforce_trains": str((workforce.get(identifier) or {}).get("Twfc_L1_Ca") or "").strip(),
            "open_edits": int(edits.get(identifier, 0)),
        }
        attributes[identifier] = row
    return attributes
