"""Each week sees only its own chart, and a name with P.C. stays whole."""

from care_ops_agent.ui.agent import _sentences, agent_facts, build_model_prompt, page_context


def test_an_abbreviation_in_a_name_is_not_split():
    text = "Look at RURAL HEALTH CORP. P.C. OF NORTHEASTERN PA). Its gap is 24.6 points."
    parts = _sentences(text)
    assert len(parts) == 2
    assert "P.C. OF NORTHEASTERN PA)" in parts[0]


def test_week_1_keeps_the_widest_bar_and_week_2_does_not_borrow_it():
    rows = [
        {
            "entity_name": "BRISTOL BAY BOROUGH",
            "state": "AK",
            "gap_pp": 49.8,
            "rate": 0.759,
            "numerator": 10,
            "denominator": 20,
        },
        {
            "entity_name": "Harbor Clinic",
            "state": "MA",
            "gap_pp": 8.0,
            "rate": 0.4,
            "numerator": 200,
            "denominator": 500,
        },
    ]
    facts = agent_facts(
        1,
        {"n_entities": 2, "n_with_rate": 2, "n_worse": 2, "threshold_pp": 5, "comparator": 0.261},
        rows,
        {"source_label": "HRSA UDS health centers", "year": 2025},
        open_tasks=0,
    )
    facts["direction"] = "lower_better"
    hidden = page_context(facts, rows, revealed=False)
    _system, user, _size = build_model_prompt("What do the bars show?", hidden)
    assert "49.8" in user
    assert "BRISTOL BAY BOROUGH" in user
    assert "hidden=0" in user
    assert "A widest bar is hidden" not in user
    week2 = page_context(facts, rows, revealed=True, order="volume")
    names = [bar["name"] for bar in week2["chart"]["bars"]]
    assert names[0] == "Harbor Clinic"
    assert "furthest" not in week2
