"""State severity and attribute associations. Neither one is ANOVA, and neither is causal."""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

from care_ops_agent.metrics.rates import wilson_interval

# Prior patients for the shrinkage. A state with this many patients is pulled halfway to the national rate.
_PRIOR_N = 100.0
_MIN_ASSOCIATION = 8
CORRELATION_NOTE = (
    "A positive correlation means both rise together. "
    "A negative correlation means one rises as the other falls. "
    "Strength is the absolute value: 0 to 0.2 is low, 0.2 to 0.6 is moderate, "
    "and 0.6 to 1.0 is strong. A value on a boundary takes the stronger label, "
    "so 0.2 is moderate and 0.6 is strong."
)

ATTRIBUTE_FIELDS = (
    ("pct_uninsured", "Uninsured"),
    ("pct_medicaid", "Medicaid"),
    ("pct_medicare", "Medicare"),
    ("pct_private", "Private insurance"),
    ("pct_below_100_fpl", "Income at or below 100% of poverty"),
    ("pct_under_18", "Age under 18"),
    ("pct_65_plus", "Age 65 and over"),
    ("pct_hispanic", "Hispanic or Latino"),
    ("pct_black", "Black or African American"),
    ("pct_white", "White"),
    ("pct_asian", "Asian"),
    ("pct_aian", "American Indian or Alaska Native"),
    ("pct_nhpi", "Native Hawaiian or Pacific Islander"),
    ("pct_rural", "Rural sites"),
    ("ftes_per_1000", "Staff FTEs per 1,000 patients"),
    ("cost_per_patient", "Cost per patient"),
)


def _cohen_h(rate: float, national: float) -> float:
    rate = min(1.0, max(0.0, rate))
    national = min(1.0, max(0.0, national))
    return 2.0 * math.asin(math.sqrt(rate)) - 2.0 * math.asin(math.sqrt(national))


def state_severity(
    rows: list[dict[str, Any]],
    *,
    direction: str,
    national: float | None,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """Ten widest state gaps after a Wilson interval and a shrinkage toward the national rate.

    The effect is Cohen's h on the shrunk rate, signed so a positive number is worse
    than the national rate. Small states are pulled toward the national rate.
    """
    if national is None:
        return []
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        state = str(row.get("state") or "").strip()
        if state:
            grouped[state].append(row)
    ranked: list[dict[str, Any]] = []
    for state, members in grouped.items():
        counted = [
            row for row in members
            if row.get("numerator") is not None and row.get("denominator") not in (None, 0)
        ]
        missing = len(members) - len(counted)
        if not counted:
            continue
        numerator = sum(float(row["numerator"]) for row in counted)
        denominator = sum(float(row["denominator"]) for row in counted)
        if denominator <= 0:
            continue
        rate = numerator / denominator
        weight = denominator / (denominator + _PRIOR_N)
        shrunk = weight * rate + (1.0 - weight) * float(national)
        effect = _cohen_h(shrunk, float(national))
        shrunk_gap_points = (shrunk - float(national)) * 100.0
        if direction == "higher_better":
            effect = -effect
            shrunk_gap_points = -shrunk_gap_points
        spread = math.sqrt(max(float(national) * (1.0 - float(national)), 1e-9) / denominator)
        z_score = (rate - float(national)) / spread
        if direction == "higher_better":
            z_score = -z_score
        whole_n = int(round(denominator))
        whole_k = min(whole_n, max(0, int(round(numerator))))
        try:
            low, high = wilson_interval(whole_k, whole_n)
        except ValueError:
            low, high = None, None
        sizes = sorted(float(row["denominator"]) for row in counted)
        median = sizes[len(sizes) // 2]
        flags = []
        if denominator < 100:
            flags.append("small N")
        if len(counted) < 3:
            flags.append("few centers")
        if missing:
            flags.append("missing rates")
        if median and sizes[-1] > 5 * median:
            flags.append("uneven center size")
        ranked.append({
            "state": state,
            "centers": len(counted),
            "patients": int(round(denominator)),
            "rate_percent": round(rate * 100.0, 1),
            "shrunk_percent": round(shrunk * 100.0, 1),
            "shrunk_gap_points": round(shrunk_gap_points, 1),
            "effect": round(effect, 3),
            "z_score": round(z_score, 2),
            "ci_low": None if low is None else round(low * 100.0, 1),
            "ci_high": None if high is None else round(high * 100.0, 1),
            "flags": flags,
        })
    ranked.sort(key=lambda item: (-item["effect"], item["state"]))
    ranked = ranked[:limit]
    for index, item in enumerate(ranked, start=1):
        item["rank"] = index
    return ranked


def _weighted_correlation(pairs: list[tuple[float, float, float]]) -> float | None:
    if len(pairs) < _MIN_ASSOCIATION:
        return None
    weight = sum(item[2] for item in pairs)
    if weight <= 0:
        return None
    mean_x = sum(item[2] * item[0] for item in pairs) / weight
    mean_y = sum(item[2] * item[1] for item in pairs) / weight
    cov = sum(item[2] * (item[0] - mean_x) * (item[1] - mean_y) for item in pairs)
    var_x = sum(item[2] * (item[0] - mean_x) ** 2 for item in pairs)
    var_y = sum(item[2] * (item[1] - mean_y) ** 2 for item in pairs)
    if var_x <= 0 or var_y <= 0:
        return None
    return cov / math.sqrt(var_x * var_y)


def correlation_strength(value: float) -> str:
    """Bucket |correlation|. 0.2 is moderate and 0.6 is strong."""
    magnitude = abs(float(value))
    if magnitude < 0.2:
        return "low"
    if magnitude < 0.6:
        return "moderate"
    return "strong"


def _attribute_value(row: dict[str, Any], key: str) -> float | None:
    attrs = row.get("attributes") or {}
    value = attrs.get(key)
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def attribute_effects(rows: list[dict[str, Any]], *, state: str = "") -> list[dict[str, Any]]:
    """Rank attributes by weighted correlation with the gap. Weights are patient counts.

    A correlation is an association. It is not a cause.
    """
    chosen = rows
    if state:
        chosen = [row for row in rows if str(row.get("state") or "") == state]
    effects = []
    for key, label in ATTRIBUTE_FIELDS:
        pairs = []
        for row in chosen:
            gap = row.get("gap_pp")
            value = _attribute_value(row, key)
            weight = row.get("denominator")
            if gap is None or value is None or weight in (None, 0):
                continue
            pairs.append((value, float(gap), float(weight)))
        correlation = _weighted_correlation(pairs)
        if correlation is None:
            continue
        rounded = round(correlation, 3)
        effects.append({
            "attribute": key,
            "label": label,
            "correlation": rounded,
            "strength": correlation_strength(rounded),
            "centers": len(pairs),
            "state": state or "US",
        })
    effects.sort(key=lambda item: (-abs(item["correlation"]), item["label"]))
    return effects
