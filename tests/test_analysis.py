"""Severity uses a shrunk effect size. Association is weighted and is not causal."""

from care_ops_agent.public.analysis import attribute_effects, correlation_strength, state_severity


def _row(state, numerator, denominator, **attrs):
    return {
        "state": state,
        "entity_name": f"{state}-{numerator}",
        "numerator": numerator,
        "denominator": denominator,
        "gap_pp": (numerator / denominator - 0.2) * 100,
        "attributes": attrs,
    }


def test_severity_shrinks_a_small_state_and_flags_it():
    rows = [
        _row("TX", 80, 100),
        _row("TX", 70, 100),
        _row("TX", 60, 100),
        _row("WY", 10, 10),
    ]
    ranked = state_severity(rows, direction="lower_better", national=0.2)
    assert ranked[0]["state"] == "TX"
    assert ranked[0]["rank"] == 1
    assert ranked[0]["shrunk_gap_points"] > 0
    wyoming = next(item for item in ranked if item["state"] == "WY")
    assert wyoming["effect"] < ranked[0]["effect"]
    assert "small N" in wyoming["flags"]
    assert "few centers" in wyoming["flags"]
    assert wyoming["ci_low"] is not None
    assert "anova" not in str(ranked).lower()


def test_correlation_strength_uses_absolute_value_buckets():
    assert correlation_strength(0.0) == "low"
    assert correlation_strength(-0.199) == "low"
    assert correlation_strength(0.2) == "moderate"
    assert correlation_strength(-0.599) == "moderate"
    assert correlation_strength(0.6) == "strong"
    assert correlation_strength(-1.0) == "strong"


def test_association_ranks_by_weighted_correlation_not_a_raw_count():
    rows = []
    for index in range(10):
        gap = 5.0 + index
        rows.append({
            "state": "TX",
            "entity_name": f"C{index}",
            "numerator": 10,
            "denominator": 100,
            "gap_pp": gap,
            "attributes": {"pct_uninsured": float(gap), "pct_medicaid": 40.0},
        })
    effects = attribute_effects(rows, state="TX")
    assert effects[0]["attribute"] == "pct_uninsured"
    assert effects[0]["correlation"] > 0.9
    assert effects[0]["strength"] == "strong"
    assert effects[0]["state"] == "TX"
    assert attribute_effects(rows[:3], state="TX") == []
    national = attribute_effects(rows)
    assert national[0]["state"] == "US"
