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
    assert "Week 1 of 5" in before
    assert "Talk to the agent" in before
    assert "Owner sign-in" not in before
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
    app = _click(app, "Where is care worse than the national rate?")
    asked = _visible(app)
    assert "Talk to the agent" in asked
    assert "The furthest behind is" not in asked
    assert "still hidden" not in asked
    assert "Answer only from this summary" not in asked
    assert app.session_state["shown_week"] == 0
    app = _click(app, "Show me the gaps")
    after = _visible(app)
    assert "Talk to the agent" in after
    assert "have a rate" in after
    assert "not configured" in after
    assert "written summary" not in after
    assert "Owner sign-in" not in after
    _field(app, "State code").set_value("TX")
    app = _run(app)
    _field(app, "Gap vs national, low").set_value("10")
    app = _run(app)
    assert app.session_state["slice_state"] == "TX"
    assert app.session_state["slice_gap_low"] == "10"

    app = _click(app, "Next: Rank patients")
    week2 = _visible(app)
    assert "Week 2 of 5" in week2
    assert "Talk to the agent" in week2
    assert "Carried forward from week 1" not in week2
    assert "Cedar Clinic" in week2
    assert "poor control (patients)" in week2 or "Severity by state" in week2
    assert "You asked." not in week2
    app = _click(app, "Show me the patient ranking")
    app = _click(app, "Back")
    assert "Week 1 of 5" in _visible(app)
    show = next(item for item in app.button if item.label == "Show me the gaps")
    assert show.disabled
    assert any(item.label == "Next: Rank patients" for item in app.button)
    app = _click(app, "Next: Rank patients")
    app = _click(app, "Add an Asana task")
    assert "Asana isn't connected in this demo" in _visible(app)
    app = _click(app, "Next: Compare attributes")
    assert "Week 3 of 5" in _visible(app)
    assert "Asana isn't connected in this demo" not in _visible(app)
    assert [item.label for item in app.selectbox] == ["State"]
    assert app.session_state["slice_state"] == "TX"
    assert app.session_state["slice_gap_low"] == "10"

    assert not any(getattr(item, "label", "") == "Free explore" for item in getattr(app, "toggle", []))

    app = _click(app, "Show me the associations")
    app = _click(app, "Next: Open Tableau")
    assert "Week 4 of 5" in _visible(app)
    assert any(item.label == "Download the Tableau Public extract" for item in app.download_button)
    assert "When a Tableau Public chart is linked" in _visible(app)
    _assert_no_menus(app)
    app = _click(app, "Show me the dashboard")
    app = _click(app, "Next: Close out")
    assert "Week 5 of 5" in _visible(app)
    app = _click(app, "Resolve this visit")
    assert "has not opened a record" in _visible(app)
    app = _click(app, "Show me the close-out")
    landed = _visible(app)
    assert "Week 1 of 5" in landed
    assert "Close-out" in landed
    assert "Back to week 1" in landed
    _assert_no_menus(app)
    shown = _visible(app)
    for needle in _FORBIDDEN:
        assert needle not in shown
    assert not app.exception


def test_weeks_2_to_4_show_counts_links_and_the_closeout(monkeypatch, tmp_path):
    """Week 2 keeps the gap and the counts. Week 3 shows the work. Week 4 links the chart and returns."""
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("CARE_OPS_OUT", str(tmp_path))
    monkeypatch.setenv("ASANA_BACKEND", "live")
    monkeypatch.setenv("ASANA_ACCESS_TOKEN", "tok")
    monkeypatch.setenv("ASANA_WORKSPACE_GID", "ws")
    monkeypatch.setenv("SALESFORCE_BACKEND", "live")
    for name in ("SF_USERNAME", "SF_PASSWORD", "SF_SECURITY_TOKEN", "SF_CLIENT_ID", "SF_CLIENT_SECRET"):
        monkeypatch.setenv(name, "x")
    monkeypatch.setenv(
        "TABLEAU_PUBLIC_URL",
        "https://public.tableau.com/app/profile/demo/viz/CareGaps/Gaps",
    )
    monkeypatch.delenv("GROQ_API_KEY", raising=False)

    def page() -> None:
        import streamlit as st
        import streamlit_app as app

        view = {
            "direction": "lower_better",
            "note": {"text": "Numeric note.", "fidelity": {"ok": True}, "backend": "deterministic"},
            "rows": [
                {
                    "entity_name": "Cedar Clinic",
                    "entity_id": "1",
                    "state": "TX",
                    "gap_pp": 20.0,
                    "rate": 0.6,
                    "numerator": 30,
                    "denominator": 50,
                    "worse": True,
                    "status": "",
                },
                {
                    "entity_name": "Harbor Clinic",
                    "entity_id": "2",
                    "state": "MA",
                    "gap_pp": 8.0,
                    "rate": 0.4,
                    "numerator": 200,
                    "denominator": 500,
                    "worse": True,
                    "status": "",
                },
            ],
            "summary": {
                "n_entities": 2,
                "n_with_rate": 2,
                "n_worse": 2,
                "threshold_pp": 5,
                "comparator": 0.3,
                "pooled_numerator": 230,
                "pooled_denominator": 550,
                "direction": "lower_better",
            },
            "definition": {
                "measure_label": "Diabetes poor control",
                "source_label": "HRSA UDS health centers",
                "year": 2025,
            },
            "source": {},
        }

        class Asana:
            def find_project(self, _name):
                return {"gid": "p1", "permalink_url": "https://app.asana.com/0/p1/list"}

            def create_task(self, _task):
                return {"gid": "9001", "permalink_url": "https://app.asana.com/0/p1/9001"}

            def get_task(self, gid):
                return {"name": "[v:visit] Diabetes poor control", "gid": gid}

            def complete_task(self, gid):
                return {"gid": gid, "completed": True, "permalink_url": "https://app.asana.com/0/p1/9001"}

        class Salesforce:
            def create_task(self, _subject):
                return {
                    "id": "00T1",
                    "success": True,
                    "url": "https://example.my.salesforce.com/lightning/r/Task/00T1/view",
                }

            def get_task(self, key):
                return {"name": "[v:visit] Diabetes poor control", "id": key}

            def complete_task(self, key):
                return {"id": key, "completed": True}

        app._asana_client = lambda: Asana()
        app._salesforce_client = lambda: Salesforce()
        app._load_view = lambda: (view, None)
        st.session_state.visit_id = "visit"
        app._init_state()
        app._render_weeks()

    app = _run(AppTest.from_function(page, default_timeout=30))
    app = _click(app, "Show me the gaps")
    app = _click(app, "Next: Rank patients")
    week2 = _visible(app)
    assert "Carried forward from week 1" not in week2
    assert "Harbor Clinic" in week2
    assert "largest caseload" in week2
    assert "Salesforce is connected." not in week2
    assert "Salesforce is not connected, so no task was created." not in week2
    _assert_no_menus(app)

    app = _click(app, "Show me the patient ranking")
    products = _visible(app)
    assert "Work products" in products
    assert "review spreadsheet" in products
    app = _click(app, "Add an Asana task")
    assert any(item.label == "View the open Asana task" for item in app.link_button)
    app = _click(app, "Add a Salesforce task")
    assert any(item.label == "View the open Salesforce task" for item in app.link_button)
    app = _click(app, "Close the Salesforce task")
    assert any(item.label == "View the closed Salesforce task" for item in app.link_button)
    assert not any(item.label == "View the open Salesforce task" for item in app.link_button)
    open_notes = " ".join(getattr(item, "value", "") for item in app.info)
    assert "A task is open in Salesforce" not in open_notes
    assert "A task is open in Asana" in open_notes
    _assert_no_menus(app)

    app = _click(app, "Next: Compare attributes")
    app = _click(app, "Show me the associations")
    app = _click(app, "Next: Open Tableau")
    assert any(item.label == "Download the Tableau Public extract" for item in app.download_button)
    assert any(item.label == "Open the Tableau Public chart" for item in app.link_button)
    assert "Download the extract on this page" not in _visible(app)
    app = _click(app, "Show me the dashboard")
    app = _click(app, "Next: Close out")
    assert "Week 5 of 5" in _visible(app)
    app = _click(app, "Resolve this visit")
    assert any(item.label == "View the closed Asana task" for item in app.link_button)
    app = _click(app, "Show me the close-out")
    landed = _visible(app)
    assert "Week 1 of 5" in landed
    assert "Close-out" in landed
    assert "Back to week 1" in landed
    assert any(item.label == "View the closed Asana task" for item in app.link_button)
    _assert_no_menus(app)


def test_week_2_count_table_includes_every_charted_location():
    """Raw N covers the same locations as the week 1 chart, not only the first five."""
    from streamlit.testing.v1 import AppTest

    def page() -> None:
        import streamlit as st
        import streamlit_app as app

        rows = []
        for index in range(7):
            rows.append({
                "entity_name": f"Clinic {index + 1:02d}",
                "entity_id": str(index),
                "state": "TX",
                "gap_pp": 30.0 - index,
                "rate": 0.4,
                "numerator": 10 + index,
                "denominator": 40,
                "worse": True,
                "status": "",
            })
        view = {
            "direction": "lower_better",
            "note": {"text": "Numeric note.", "fidelity": {"ok": True}, "backend": "deterministic"},
            "rows": rows,
            "summary": {
                "n_entities": 7,
                "n_with_rate": 7,
                "n_worse": 7,
                "threshold_pp": 5,
                "comparator": 0.3,
                "pooled_numerator": 91,
                "pooled_denominator": 280,
                "direction": "lower_better",
            },
            "definition": {
                "measure_label": "Diabetes poor control",
                "source_label": "HRSA UDS health centers",
                "year": 2025,
            },
            "source": {},
        }
        app._load_view = lambda: (view, None)
        st.session_state.visit_id = "visit"
        app._init_state()
        app._render_weeks()

    app = _run(AppTest.from_function(page, default_timeout=30))
    app = _click(app, "Show me the gaps")
    app = _click(app, "Next: Rank patients")
    frame = app.dataframe[0].value
    assert list(frame["Name"]) == [f"Clinic {index + 1:02d}" for index in range(6, -1, -1)]
    assert "Poor control (patients)" in frame.columns
    assert "Good control (patients)" in frame.columns


def test_week_3_volume_leader_can_sit_outside_the_top_five_gaps():
    """The largest poor-control caseload is chosen from every row, not the five widest gaps."""
    from streamlit.testing.v1 import AppTest

    def page() -> None:
        import streamlit as st
        import streamlit_app as app

        rows = []
        for index in range(5):
            rows.append({
                "entity_name": f"Wide {index}",
                "entity_id": str(index),
                "state": "TX",
                "gap_pp": 40.0 - index,
                "rate": 0.5,
                "numerator": 10,
                "denominator": 40,
                "worse": True,
                "status": "",
            })
        rows.append({
            "entity_name": "Quiet Clinic",
            "entity_id": "q",
            "state": "MA",
            "gap_pp": 1.0,
            "rate": 0.8,
            "numerator": 400,
            "denominator": 500,
            "worse": True,
            "status": "",
        })
        view = {
            "direction": "lower_better",
            "note": {"text": "Numeric note.", "fidelity": {"ok": True}, "backend": "deterministic"},
            "rows": rows,
            "summary": {
                "n_entities": 6,
                "n_with_rate": 6,
                "n_worse": 5,
                "threshold_pp": 5,
                "comparator": 0.3,
                "pooled_numerator": 450,
                "pooled_denominator": 700,
                "direction": "lower_better",
            },
            "definition": {
                "measure_label": "Diabetes poor control",
                "source_label": "HRSA UDS health centers",
                "year": 2025,
            },
            "source": {},
        }
        app._load_view = lambda: (view, None)
        st.session_state.visit_id = "visit"
        app._init_state()
        app._render_weeks()

    app = _run(AppTest.from_function(page, default_timeout=30))
    app = _click(app, "Show me the gaps")
    app = _click(app, "Next: Rank patients")
    text = _visible(app)
    assert "Quiet Clinic" in text
    assert "largest caseload" in text
    names = list(app.dataframe[0].value["Name"])
    assert names[0] == "Quiet Clinic"
    assert "Wide 0" in names


def _ask(app, text: str):
    next(item for item in app.text_input if item.label == "Your question or insight").set_value(text)
    next(item for item in app.button if item.label == "Tell the agent").click()
    app.run()
    assert not app.exception, app.exception
    return app


def test_typed_insight_reveals_only_on_a_match():
    """A matching typed answer is Show me. A wrong one leaves the finding hidden."""
    from streamlit.testing.v1 import AppTest

    def page() -> None:
        import streamlit as st
        import streamlit_app as app
        from care_ops_agent.public.walkthrough import Prompt

        view = {
            "note": {"text": "Numeric note.", "fidelity": {"ok": True}, "backend": "deterministic"},
            "rows": [{
                "entity_name": "Cedar Clinic",
                "entity_id": "030050",
                "state": "TX",
                "gap_pp": 12.5,
                "rate": 0.4,
                "numerator": 40,
                "denominator": 100,
                "worse": True,
                "status": "",
            }],
            "summary": {
                "n_entities": 2,
                "n_with_rate": 2,
                "n_worse": 1,
                "threshold_pp": 5,
                "comparator": 0.275,
                "pooled_numerator": 40,
                "pooled_denominator": 100,
            },
            "definition": {
                "measure_label": "Diabetes poor control",
                "source_label": "HRSA UDS health centers",
                "year": 2025,
            },
            "source": {},
        }
        app._load_view = lambda: (view, None)
        st.session_state.visit_id = "abc123"
        app._init_state()
        if st.button("Start over"):
            app._apply(Prompt(
                id="start-over",
                label="Start over",
                reset=True,
                goto="brief",
                clear_slice=True,
            ))
        app._render_weeks()

    app = AppTest.from_function(page, default_timeout=30).run()
    assert not app.exception, app.exception
    assert "Talk to the agent" in _visible(app)
    assert "The furthest behind is" not in _visible(app)
    app.session_state["last_reply"] = {
        "week": 1,
        "user_text": "Show me",
        "shown": True,
        "text": "The furthest behind is Cedar Clinic at 40.0 percent, 12.5 points worse.",
        "backend": "deterministic",
        "fallback_reason": None,
        "fidelity": {"ok": True},
    }
    app.session_state["shown_week"] = 0
    app = app.run()
    assert not app.exception, app.exception
    stored = _visible(app)
    assert "Talk to the agent" in stored
    assert "The furthest behind is" not in stored
    assert "12.5 points" not in stored
    assert app.session_state["shown_week"] == 0

    app = _ask(app, "Bravo Clinic is the worst")
    wrong = _visible(app)
    assert app.session_state["shown_week"] == 0
    assert "The furthest behind is" not in wrong
    assert "still hidden" not in wrong
    assert "Answer only from this summary" not in wrong
    assert "Look at the chart and table above" in wrong
    assert "You asked." in wrong
    assert wrong.find("You asked.") < wrong.find("Look at the chart and table above")
    assert "Bravo Clinic is the worst" in wrong
    assert "Talk to the agent" in wrong
    app.session_state["last_reply"] = {
        "week": 1,
        "user_text": "What should we look at next?",
        "shown": False,
        "text": "Look next at the wider bars.",
        "backend": "groq",
        "fallback_reason": None,
        "fidelity": {"ok": True},
    }
    app = app.run()
    model_view = _visible(app)
    assert "Look next at the wider bars." in model_view
    assert "You asked." in model_view
    assert "What should we look at next?" in model_view
    assert model_view.find("You asked.") < model_view.find("Look next at the wider bars.")

    app = _ask(app, "   ")
    assert app.session_state["shown_week"] == 0
    assert "The furthest behind is" not in _visible(app)

    app = _ask(app, "Cedar Clinic is the worst")
    found = _visible(app)
    assert app.session_state["shown_week"] >= 1
    assert "The furthest behind is" in found
    assert "Cedar Clinic" in found
    assert "12.5 points" in found
    show = next(item for item in app.button if item.label == "Show me the gaps")
    assert show.disabled

    app = _click(app, "Start over")
    cleared = _visible(app)
    assert app.session_state["last_reply"] == {}
    assert app.session_state["shown_week"] == 0
    assert "The furthest behind is" not in cleared
    assert "12.5 points" not in cleared
    app = _ask(app, "What should we look at next?")
    again = _visible(app)
    assert app.session_state["shown_week"] == 0
    assert "The furthest behind is" not in again
    assert "still hidden" not in again


def _scroll_srcdocs(app) -> list[str]:
    found = []
    for node in app.main:
        srcdoc = str(getattr(node, "srcdoc", "") or "")
        if "week-scroll" in srcdoc and "scrollTo" in srcdoc:
            found.append(srcdoc)
    return found


def _script(rows):
    import streamlit as st
    import streamlit_app as app

    view = {
        "direction": "lower_better",
        "note": {"text": "Numeric note.", "fidelity": {"ok": True}, "backend": "deterministic"},
        "rows": rows,
        "summary": {
            "n_entities": len(rows),
            "n_with_rate": len(rows),
            "n_worse": len(rows),
            "threshold_pp": 5,
            "comparator": 0.3,
            "pooled_numerator": 100,
            "pooled_denominator": 400,
            "direction": "lower_better",
        },
        "definition": {
            "measure_label": "Diabetes poor control",
            "source_label": "HRSA UDS health centers",
            "year": 2025,
        },
        "source": {},
    }
    app._load_view = lambda: (view, None)
    st.session_state.visit_id = "visit"
    app._init_state()
    app._render_weeks()


def test_week_change_renders_a_scroll_to_the_top():
    """Each week mounts its own scroll frame, so next and back start at the top."""
    from streamlit.testing.v1 import AppTest

    rows = [{
        "entity_name": "Cedar Clinic",
        "entity_id": "1",
        "state": "TX",
        "gap_pp": 12.5,
        "rate": 0.4,
        "numerator": 30,
        "denominator": 50,
        "worse": True,
        "status": "",
    }]
    app = _run(AppTest.from_function(_script, default_timeout=30, args=(rows,)))
    first = _scroll_srcdocs(app)[0]
    assert 'data-week="1"' in first
    assert 'data-token="1"' in first
    for marker in (
        'data-testid="stMain"',
        'data-testid="stAppViewContainer"',
        "section.main",
        "documentElement",
        "window.top",
        "setTimeout(scrollAll, delay)",
        "50, 250, 600, 1200",
    ):
        assert marker in first
    app = _click(app, "Show me the gaps")
    assert 'data-week="1"' in _scroll_srcdocs(app)[0]
    assert 'data-token="1"' in _scroll_srcdocs(app)[0]
    app = _click(app, "Next: Rank patients")
    assert "Week 2 of 5" in _visible(app)
    nxt = _scroll_srcdocs(app)[0]
    assert 'data-week="2"' in nxt
    assert 'data-week="1"' not in nxt
    assert 'data-token="2"' in nxt
    app = _click(app, "Back")
    assert "Week 1 of 5" in _visible(app)
    assert 'data-week="1"' in _scroll_srcdocs(app)[0]
    assert 'data-token="3"' in _scroll_srcdocs(app)[0]


def test_salesforce_note_appears_only_after_the_button(monkeypatch):
    """Arriving at week 2 is quiet. The note follows the button, then a week change clears it."""
    from streamlit.testing.v1 import AppTest

    monkeypatch.delenv("SALESFORCE_BACKEND", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    rows = [{
        "entity_name": "Cedar Clinic",
        "entity_id": "1",
        "state": "TX",
        "gap_pp": 12.5,
        "rate": 0.4,
        "numerator": 30,
        "denominator": 50,
        "worse": True,
        "status": "",
    }]
    app = _run(AppTest.from_function(_script, default_timeout=30, args=(rows,)))
    app = _click(app, "Show me the gaps")
    app = _click(app, "Next: Rank patients")
    assert "Week 2 of 5" in _visible(app)
    assert "Salesforce is not connected, so no task was created." not in _visible(app)
    app = _click(app, "Add a Salesforce task")
    assert "Salesforce is not connected, so no task was created." in _visible(app)
    app = _click(app, "Show me the patient ranking")
    assert "Salesforce is not connected, so no task was created." in _visible(app)
    app = _click(app, "Next: Compare attributes")
    assert "Week 3 of 5" in _visible(app)
    assert "Salesforce is not connected, so no task was created." not in _visible(app)
    app = _click(app, "Back")
    assert "Week 2 of 5" in _visible(app)
    assert "Salesforce is not connected, so no task was created." not in _visible(app)


def test_week_3_state_selector_recomputes_the_correlation_table():
    """All US is the default. Choosing a state replaces the table with that state's correlations."""
    from streamlit.testing.v1 import AppTest

    rows = []
    for index in range(8):
        gap = 4.0 + index
        rows.append({
            "entity_name": f"Texas {index}",
            "entity_id": f"t{index}",
            "state": "TX",
            "gap_pp": gap,
            "rate": 0.4,
            "numerator": 20,
            "denominator": 50,
            "worse": True,
            "status": "",
            "attributes": {"pct_uninsured": float(gap), "pct_medicaid": 15.0},
        })
        rows.append({
            "entity_name": f"California {index}",
            "entity_id": f"c{index}",
            "state": "CA",
            "gap_pp": gap,
            "rate": 0.4,
            "numerator": 20,
            "denominator": 50,
            "worse": True,
            "status": "",
            "attributes": {"pct_uninsured": 15.0, "pct_medicaid": float(gap)},
        })
    app = _run(AppTest.from_function(_script, default_timeout=30, args=(rows,)))
    app = _click(app, "Show me the gaps")
    app = _click(app, "Next: Rank patients")
    app = _click(app, "Show me the patient ranking")
    app = _click(app, "Next: Compare attributes")
    shown = _visible(app)
    assert "Associations for all US" in shown
    assert "both rise together" in shown
    assert "0.2 is moderate" in shown
    frame = app.dataframe[0].value
    assert set(frame["state"]) == {"US"}
    assert "strength" in frame.columns
    assert set(frame["strength"]) <= {"low", "moderate", "strong"}
    app.selectbox[0].select("CA")
    app = _run(app)
    chosen = _visible(app)
    assert "Associations in CA" in chosen
    assert "Associations for all US" not in chosen
    table = app.dataframe[0].value
    assert set(table["state"]) == {"CA"}
    assert table.iloc[0]["label"] == "Medicaid"
    assert table.iloc[0]["strength"] == "strong"


def _locked_week(week, rows, opened):
    import streamlit as st
    import streamlit_app as app

    view = {
        "direction": "lower_better",
        "note": {"text": "Numeric note.", "fidelity": {"ok": True}, "backend": "deterministic"},
        "rows": rows,
        "summary": {
            "n_entities": len(rows),
            "n_with_rate": len(rows),
            "n_worse": len(rows),
            "threshold_pp": 5,
            "comparator": 0.3,
            "pooled_numerator": 100,
            "pooled_denominator": 400,
            "direction": "lower_better",
        },
        "definition": {
            "measure_label": "Diabetes poor control",
            "source_label": "HRSA UDS health centers",
            "year": 2025,
        },
        "source": {},
    }
    app._load_view = lambda: (view, None)
    app._init_state()
    st.session_state.visit_id = "visit"
    if not st.session_state.get("_test_boot"):
        st.session_state.week = int(week)
        st.session_state.shown_week = int(week) - 1
        st.session_state.opened = list(opened or [])
        st.session_state._test_boot = 1
    app._render_weeks()


def _association_page_rows():
    rows = []
    for index in range(8):
        gap = 4.0 + index
        rows.append({
            "entity_name": f"Texas {index}",
            "entity_id": f"t{index}",
            "state": "TX",
            "gap_pp": gap,
            "rate": 0.4,
            "numerator": 20,
            "denominator": 50,
            "worse": True,
            "status": "",
            "attributes": {"pct_uninsured": float(gap), "pct_medicaid": 15.0},
        })
        rows.append({
            "entity_name": f"California {index}",
            "entity_id": f"c{index}",
            "state": "CA",
            "gap_pp": gap,
            "rate": 0.4,
            "numerator": 20,
            "denominator": 50,
            "worse": True,
            "status": "",
            "attributes": {"pct_uninsured": 15.0, "pct_medicaid": 30.0 - gap},
        })
    return rows


def _next_button(app, label: str):
    return next(item for item in app.button if item.label == label)


def test_typed_findings_unlock_weeks_3_to_5(monkeypatch):
    """A close typed finding is Show me. A wrong claim or a question leaves Next locked."""
    from streamlit.testing.v1 import AppTest

    from care_ops_agent.public.analysis import attribute_effects

    monkeypatch.delenv("TABLEAU_PUBLIC_URL", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    rows = _association_page_rows()
    lead = attribute_effects(rows)[0]
    sign = "negative" if lead["correlation"] < 0 else "positive"
    matched = f"{lead['label']} is a {lead['strength']} {sign} association"
    wrong = f"{lead['label']} is a low {'positive' if sign == 'negative' else 'negative'} association"

    app = _run(AppTest.from_function(_locked_week, default_timeout=30, args=(3, rows, [])))
    assert _next_button(app, "Next: Open Tableau").disabled
    app = _ask(app, "Which attribute is most associated with the gap?")
    assert app.session_state["shown_week"] == 2
    assert _next_button(app, "Next: Open Tableau").disabled
    app = _ask(app, wrong)
    assert app.session_state["shown_week"] == 2
    assert _next_button(app, "Next: Open Tableau").disabled
    app = _ask(app, matched)
    assert app.session_state["shown_week"] >= 3
    assert not _next_button(app, "Next: Open Tableau").disabled
    assert "Yes." in _visible(app)
    assert lead["label"] in _visible(app)
    assert 'data-week="3"' in _scroll_srcdocs(app)[0]

    app = _run(AppTest.from_function(_locked_week, default_timeout=30, args=(4, rows, [])))
    assert _next_button(app, "Next: Close out").disabled
    app = _ask(app, "Is a Tableau Public chart linked?")
    assert app.session_state["shown_week"] == 3
    assert _next_button(app, "Next: Close out").disabled
    app = _ask(app, "A Tableau Public chart is linked.")
    assert app.session_state["shown_week"] == 3
    assert _next_button(app, "Next: Close out").disabled
    app = _ask(app, "A Tableau Public chart is not linked.")
    assert app.session_state["shown_week"] >= 4
    assert not _next_button(app, "Next: Close out").disabled
    assert "Yes." in _visible(app)
    assert 'data-week="4"' in _scroll_srcdocs(app)[0]

    opened = [
        {"system": "asana", "session_id": "visit"},
        {"system": "salesforce", "session_id": "visit"},
    ]
    app = _run(AppTest.from_function(_locked_week, default_timeout=30, args=(5, rows, opened)))
    show = _next_button(app, "Show me the close-out")
    assert not show.disabled
    app = _ask(app, "What should we close?")
    assert app.session_state["week"] == 5
    assert app.session_state["shown_week"] == 4
    assert not _next_button(app, "Show me the close-out").disabled
    app = _ask(app, "Resolve closes 9 tasks from this visit.")
    assert app.session_state["week"] == 5
    assert app.session_state["shown_week"] == 4
    app = _ask(app, "Resolve closes 2 tasks from this visit.")
    assert app.session_state["week"] == 1
    assert "Close-out" in _visible(app)
    assert not _next_button(app, "Next: Rank patients").disabled
    assert 'data-week="1"' in _scroll_srcdocs(app)[0]
