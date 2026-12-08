"""Resolve checks every system before it closes the first task."""

from streamlit.testing.v1 import AppTest


def test_resolve_does_not_close_asana_when_salesforce_is_missing(monkeypatch, tmp_path):
    monkeypatch.setenv("CARE_OPS_OUT", str(tmp_path))
    monkeypatch.setenv("ASANA_BACKEND", "live")
    monkeypatch.setenv("ASANA_ACCESS_TOKEN", "tok")
    monkeypatch.setenv("ASANA_WORKSPACE_GID", "ws")
    monkeypatch.delenv("SALESFORCE_BACKEND", raising=False)
    calls = []

    def page() -> None:
        import streamlit as st
        import streamlit_app as app

        class Fake:
            def get_task(self, key):
                calls.append(f"get_task {key}")
                return {"name": "[v:abc123] Diabetes"}

            def complete_task(self, key):
                calls.append(f"complete_task {key}")
                return {"gid": key}

        app._asana_client = lambda: Fake()
        app._load_view = lambda: (
            {
                "note": {"text": "Numeric note.", "fidelity": {"ok": True}, "backend": "deterministic"},
                "rows": [],
                "summary": {},
                "definition": {"measure_label": "Diabetes"},
                "source": {},
            },
            None,
        )
        st.session_state.visit_id = "abc123"
        app._init_state()
        st.session_state.week = 5
        st.session_state.shown_week = 5
        if not st.session_state.opened:
            st.session_state.opened = [
                {"system": "asana", "key": "T1", "name": "[v:abc123] Diabetes", "session_id": "abc123"},
                {"system": "salesforce", "key": "S1", "name": "[v:abc123] Diabetes", "session_id": "abc123"},
            ]
        app._render_weeks()

    app = AppTest.from_function(page, default_timeout=30).run()
    assert not app.exception
    next(item for item in app.button if item.label == "Resolve this visit").click()
    app = app.run()
    assert not app.exception
    shown = " ".join(item.value for item in app.info)
    assert "no task was closed" in shown
    assert calls == []
    assert app.session_state["finished"] is False
    assert [row["key"] for row in app.session_state["opened"]] == ["T1", "S1"]


def _visible(app) -> str:
    chunks = []
    for name in ("markdown", "text", "caption", "info", "subheader"):
        for item in getattr(app, name, []):
            chunks.append(str(getattr(item, "value", "")))
    return "\n".join(chunks)


def test_finish_replaces_week_four(monkeypatch, tmp_path):
    monkeypatch.setenv("CARE_OPS_OUT", str(tmp_path))
    monkeypatch.delenv("ASANA_BACKEND", raising=False)
    monkeypatch.delenv("SALESFORCE_BACKEND", raising=False)

    def page() -> None:
        import streamlit as st
        import streamlit_app as app

        app._load_view = lambda: (
            {
                "note": {"text": "Numeric note.", "fidelity": {"ok": True}, "backend": "deterministic"},
                "rows": [],
                "summary": {},
                "definition": {"measure_label": "Diabetes"},
                "source": {},
            },
            None,
        )
        st.session_state.visit_id = "abc123"
        app._init_state()
        st.session_state.week = 5
        st.session_state.shown_week = 5
        st.session_state.created_systems = ["asana"]
        st.session_state.opened = []
        st.session_state.closed_summary = "Closed the Asana task you created. The owner's original list was left as it is."
        app._render_weeks()

    app = AppTest.from_function(page, default_timeout=30).run()
    assert not app.exception
    next(item for item in app.button if item.label == "Finish the story").click()
    app = app.run()
    assert not app.exception
    shown = _visible(app)
    assert "You finished the five weeks" in shown
    assert "Week 5 of 5" not in shown
    assert "Close the loop" not in shown
    assert "Closed the Asana task you created." not in shown
    assert "when connected" not in shown
    assert "You opened a task for this visit and then closed it." in shown
    assert "saved the spreadsheet" not in shown
    assert "opened the tasks" not in shown


def test_open_task_line_survives_back(monkeypatch, tmp_path):
    monkeypatch.setenv("CARE_OPS_OUT", str(tmp_path))

    def page() -> None:
        import streamlit as st
        import streamlit_app as app

        app._load_view = lambda: (
            {
                "note": {"text": "Numeric note.", "fidelity": {"ok": True}, "backend": "deterministic"},
                "rows": [],
                "summary": {},
                "definition": {"measure_label": "Diabetes"},
                "source": {},
            },
            None,
        )
        st.session_state.visit_id = "abc123"
        app._init_state()
        if not st.session_state.opened:
            st.session_state.opened = [
                {"system": "asana", "key": "T1", "name": "[v:abc123] Diabetes", "session_id": "abc123"},
            ]
            st.session_state.week = 2
            st.session_state.shown_week = 2
        st.session_state.action_notes = {}
        app._render_weeks()

    app = AppTest.from_function(page, default_timeout=30).run()
    assert not app.exception
    assert "A task is open in Asana for this visit." in _visible(app)
    next(item for item in app.button if item.label == "Next: Compare attributes").click()
    app = app.run()
    next(item for item in app.button if item.label == "Back").click()
    app = app.run()
    assert not app.exception
    assert "A task is open in Asana for this visit." in _visible(app)
    assert app.session_state["opened"][0]["key"] == "T1"


def test_foreign_open_task_is_not_this_visit(monkeypatch, tmp_path):
    monkeypatch.setenv("CARE_OPS_OUT", str(tmp_path))

    def page() -> None:
        import streamlit as st
        import streamlit_app as app

        app._load_view = lambda: (
            {
                "note": {"text": "Numeric note.", "fidelity": {"ok": True}, "backend": "deterministic"},
                "rows": [],
                "summary": {},
                "definition": {"measure_label": "Diabetes"},
                "source": {},
            },
            None,
        )
        st.session_state.visit_id = "abc123"
        app._init_state()
        st.session_state.week = 3
        st.session_state.shown_week = 3
        st.session_state.action_notes = {}
        st.session_state.opened = [
            {"system": "asana", "key": "T9", "name": "[v:other] Diabetes", "session_id": "other"},
        ]
        app._render_weeks()

    app = AppTest.from_function(page, default_timeout=30).run()
    assert not app.exception
    assert "A task is open in Asana for this visit." not in _visible(app)


def test_download_does_not_announce_a_saved_copy(monkeypatch, tmp_path):
    monkeypatch.setenv("CARE_OPS_OUT", str(tmp_path))

    def page() -> None:
        import streamlit as st
        import streamlit_app as app

        app._load_view = lambda: (
            {
                "note": {"text": "Numeric note.", "fidelity": {"ok": True}, "backend": "deterministic"},
                "rows": [],
                "summary": {},
                "definition": {"measure_label": "Diabetes"},
                "source": {},
            },
            None,
        )
        st.session_state.visit_id = "abc123"
        app._init_state()
        st.session_state.week = 2
        st.session_state.shown_week = 2
        app._render_weeks()

    app = AppTest.from_function(page, default_timeout=30).run()
    assert not app.exception
    before = " ".join(str(item.value) for item in app.caption)
    assert "Started care_gap_review.xlsx." not in before
    assert "Saves care_gap_review.xlsx" not in before
    next(item for item in app.download_button if item.label == "Download the Excel review").click()
    app = app.run()
    assert not app.exception
    after = " ".join(str(item.value) for item in app.caption)
    assert "Started care_gap_review.xlsx." not in after
    next(item for item in app.button if item.label == "Next: Compare attributes").click()
    app = app.run()
    assert not app.exception
    cleared = " ".join(str(item.value) for item in app.caption)
    assert "Started care_gap_review.xlsx." not in cleared
