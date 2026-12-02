"""Selections survive steps that do not draw the widget that owns them.

Streamlit deletes a widget key at the end of a run that did not render that
widget. source, measure, state, and name are those keys on this page.
"""

import os
from pathlib import Path

import pytest

psycopg = pytest.importorskip("psycopg")

ROOT = Path(__file__).resolve().parents[1]
_FORBIDDEN = (
    "/home/",
    "/opt/",
    "/usr/",
    "/tmp/",
    "/var/",
    "/agent/",
    "/workspace/",
    "site-packages",
    "ASANA_",
    "SF_",
    "TABLEAU_PUBLIC_URL",
    "CARE_OPS_PG_DSN",
)


def _dsn() -> str:
    return os.environ.get("CARE_OPS_PG_DSN", "postgresql://postgres@localhost:5433/care_ops")


def _load_fixture(dsn: str) -> None:
    from care_ops_agent.public.load import load_rows

    note = "Unavailable. Table 7 has counts only."
    hrsa = []
    for measure_id, numerator in (
        ("diabetes_poor_control", 40),
        ("bp_control", 70),
        ("breast_cancer_screening", 60),
    ):
        hrsa.append({
            "reporting_year": 2025,
            "bhcmis_id": "030050",
            "health_center_name": "Cedar Clinic",
            "city": "Dallas",
            "state": "TX",
            "measure_id": measure_id,
            "numerator": numerator,
            "denominator": 100,
            "published_percent": None if measure_id != "breast_cancer_screening" else 60.0,
            "percent_status": "unavailable" if measure_id != "breast_cancer_screening" else "published",
            "percent_note": note if measure_id != "breast_cancer_screening" else "Table 6B published percent.",
        })
    places = []
    for fips, abbr, state, county, measures in (
        ("48453", "TX", "Texas", "Travis", {"diabetes_prevalence": 9.5, "bp_medication": 80.0, "mammography": 74.0}),
        ("01001", "AL", "Alabama", "Autauga", {"diabetes_prevalence": 13.3, "bp_medication": 76.0, "mammography": 68.0}),
    ):
        for measure_id, percent in measures.items():
            places.append({
                "county_fips": fips,
                "state_abbr": abbr,
                "state_name": state,
                "county_name": county,
                "total_population": 1000,
                "pop_18plus": 800,
                "measure_id": measure_id,
                "crude_percent": percent,
                "published_ci_low": None,
                "published_ci_high": None,
            })
    cms = [{
        "contract_id": "H0028",
        "organization_type": "Local CCP",
        "contract_name": "Humana",
        "parent_organization": "Humana Inc.",
        "measure_code": code,
        "measure_id": measure_id,
        "measure_name": measure_id,
        "measurement_period": "01/01/2025 - 12/31/2025",
        "published_percent": 70,
        "status": None,
    } for code, measure_id in (
        ("C01", "breast_cancer_screening"),
        ("C12", "diabetes_blood_sugar_controlled"),
        ("C14", "bp_control"),
    )]
    result = load_rows(
        dsn,
        hrsa=hrsa,
        places=places,
        cms=cms,
        hashes={"hrsa_uds": "apptest", "cdc_places": "apptest", "cms_stars": "apptest"},
    )
    assert result["failed"] == []


def _visible(app) -> str:
    chunks = []
    for name in ("markdown", "text", "caption", "error", "warning", "info", "subheader", "header", "title"):
        for item in getattr(app, name, []):
            chunks.append(str(getattr(item, "value", "")))
    return "\n".join(chunks)


def _run(app):
    app.run()
    assert not app.exception, app.exception
    return app


def _click(app, label: str):
    next(item for item in app.button if item.label == label).click()
    return _run(app)


def _field(app, label: str):
    return next(item for item in app.text_input if item.label == label)


def _assert_no_menus(app) -> None:
    for kind in ("selectbox", "multiselect", "expander"):
        assert len(list(getattr(app, kind))) == 0


def test_four_weeks_keep_filters_and_do_not_show_paths(monkeypatch):
    """Walk all four weeks. A state chosen on week 1 is still there after coming back."""
    from streamlit.testing.v1 import AppTest

    dsn = _dsn()
    monkeypatch.setenv("CARE_OPS_ALLOW_LOCAL", "1")
    monkeypatch.setenv("CARE_OPS_PG_DSN", dsn)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("ASANA_BACKEND", raising=False)
    monkeypatch.delenv("SALESFORCE_BACKEND", raising=False)
    try:
        psycopg.connect(dsn, connect_timeout=3).close()
    except Exception:
        pytest.skip("no local PostgreSQL")
    _load_fixture(dsn)

    app = _run(AppTest.from_file(str(ROOT / "streamlit_app.py"), default_timeout=90))
    before = _visible(app)
    assert "Week 1 of 4" in before
    assert "Talk to the agent" in before
    assert "have a rate" not in before
    assert len(list(app.expander)) == 0
    assert "stBaseButton-primary" in before and "stDownloadButton" in before and "#FFFFFF" in before
    _assert_no_menus(app)
    order = []
    for node in app.main:
        kind = str(getattr(node, "type", "") or "")
        raw = getattr(node, "value", "")
        text = raw if isinstance(raw, str) else ""
        order.append((kind, text))
    chart_at = next(i for i, (kind, _text) in enumerate(order) if "chart" in kind or "vega" in kind)
    talk_at = next(i for i, (_kind, text) in enumerate(order) if "Talk to the agent" in text)
    assert chart_at < talk_at
    app = _click(app, "Show me the gaps")
    after = _visible(app)
    assert "Talk to the agent" in after
    assert "have a rate" in after
    assert "hosted model was not used" in after
    _field(app, "State code").set_value("TX")
    app = _run(app)
    next(item for item in app.text_input if item.label == "Name contains").set_value("Cedar")
    app = _run(app)
    assert app.session_state["slice_state"] == "TX"
    assert app.session_state["slice_search"] == "Cedar"

    app = _click(app, "Next: Diagnose")
    app = _click(app, "Show me who is furthest behind")
    app = _click(app, "Back")
    assert "Week 1 of 4" in _visible(app)
    show = next(item for item in app.button if item.label == "Show me the gaps")
    assert show.disabled
    assert any(item.label == "Next: Diagnose" for item in app.button)
    app = _click(app, "Next: Diagnose")
    app = _click(app, "Next: Do the work")
    assert "Week 3 of 4" in _visible(app)
    _assert_no_menus(app)
    assert app.session_state["slice_state"] == "TX"
    assert app.session_state["slice_search"] == "Cedar"

    assert not any(getattr(item, "label", "") == "Free explore" for item in getattr(app, "toggle", []))

    app = _click(app, "Show me the work products")
    app = _click(app, "Add an Asana task")
    assert "Asana isn't connected in this demo" in _visible(app)
    app = _click(app, "Next: Close out")
    assert "Asana isn't connected in this demo" not in _visible(app)
    assert "Week 4 of 4" in _visible(app)
    _assert_no_menus(app)
    app = _click(app, "Show me the close-out")
    _assert_no_menus(app)
    app = _click(app, "Resolve this visit")
    assert "has not opened a record" in _visible(app)
    shown = _visible(app)
    for needle in _FORBIDDEN:
        assert needle not in shown
    assert not app.exception
