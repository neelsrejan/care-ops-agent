"""Hosted care-gap walkthrough.

Streamlit Community Cloud runs this file. Python computes every rate from the
public Postgres rows. A model may only rewrite a sentence. A missing connection
string stops the page with the variable name and where to get it.
"""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd
import streamlit as st

from care_ops_agent.public import catalog
from care_ops_agent.public.dsn import HostedDatabaseRequired, public_text, require_hosted_dsn
from care_ops_agent.public.integrations import credential_gaps, live_status
from care_ops_agent.public.query import build_view
from care_ops_agent.public.secrets import SECRET_NAMES, apply_secret_values
from care_ops_agent.act import (
    asana_ready,
    close_one,
    open_asana,
    open_salesforce,
    salesforce_ready,
    seed_keys,
)
from care_ops_agent.export.sheet import table_xlsx
from care_ops_agent.export.tableau import public_walkthrough_extract
from care_ops_agent.public.analysis import attribute_effects, state_severity
from care_ops_agent.public.integrations import configured_tableau_url, tableau_embed_url
from care_ops_agent.ui.agent import (
    agent_caption,
    agent_facts,
    agent_turn,
    example_prompts,
    insight_matches,
    page_context,
    reveal_on_insight,
)
from care_ops_agent.ui.plain import (
    chart_label,
    closed_sentence,
    closeout_sentence,
    column_titles,
    group_large_counts,
    opened_task_message,
    safe_prose,
    tableau_unlinked_message,
    visitor_connections_note,
    visitor_count_note,
    visitor_data_message,
    visitor_unavailable,
    volume_insight,
    work_products_sentence,
)
from care_ops_agent.ui.weeks import WEEKS
from care_ops_agent.visits import Ledger, Tracked, Visit, VisitError
from care_ops_agent.public.walkthrough import (
    CHART_LIMIT,
    DEFAULT_FOCUS,
    DEFAULT_SOURCE,
    FOCUSES,
    SOURCE_SHORT,
    STEPS,
    Prompt,
    direction_sentence,
    filter_rows,
    guide_copy,
    measure_for,
    prompts_for,
    recommendation_note,
    step_index,
    split_counts,
    table_records,
    widest_rows,
)


def _secret(name: str) -> str:
    try:
        value = st.secrets[name]
    except Exception:
        return ""
    return str(value or "").strip()


def _secret_map() -> dict[str, str]:
    return {name: _secret(name) for name in SECRET_NAMES}


def _apply_secrets() -> None:
    apply_secret_values(_secret_map())


def _fingerprint() -> str:
    raw = os.environ.get("CARE_OPS_PG_DSN", "") or os.environ.get("DATABASE_URL", "")
    return hashlib.sha256(raw.encode()).hexdigest()[:12]


def _integration_fingerprint() -> str:
    blob = "\n".join(os.environ.get(name, "") for name in SECRET_NAMES)
    return hashlib.sha256(blob.encode()).hexdigest()[:12]


@st.cache_data(ttl=300, show_spinner=False)
def _probes(fingerprint: str, visit_id: str) -> list[dict]:
    del fingerprint
    return live_status(visit_id=visit_id)


@st.cache_data(ttl=300, show_spinner=False)
def _load(source_id: str, measure_id: str, fingerprint: str) -> dict:
    del fingerprint
    import psycopg

    with psycopg.connect(require_hosted_dsn(), autocommit=True) as con:
        return build_view(con, source_id, measure_id)


def _percent(rate: float | None) -> str:
    if rate is None:
        return ""
    return f"{rate * 100:.1f}"


# Widget keys. Streamlit deletes a widget key at the end of a run that did not
# render that widget. Re-assigning the key before any widget is created writes
# it into this run's session state, which keeps the value. source_id and
# measure_id are the free-explore query boxes. slice_state and the gap bounds
# are the filters, drawn on week 1 and on the slice step.
_KEPT_WIDGET_KEYS = (
    "source_id",
    "measure_id",
    "slice_state",
    "slice_search",
    "slice_gap_low",
    "slice_gap_high",
    "association_state",
)


def _init_state() -> None:
    for key in _KEPT_WIDGET_KEYS:
        if key in st.session_state:
            st.session_state[key] = st.session_state[key]
    st.session_state.setdefault("step", 0)
    st.session_state.setdefault("focus_id", DEFAULT_FOCUS)
    st.session_state.setdefault("source_id", DEFAULT_SOURCE)
    st.session_state.setdefault(
        "measure_id",
        measure_for(st.session_state.focus_id, st.session_state.source_id),
    )
    st.session_state.setdefault("slice_state", "")
    st.session_state.setdefault("slice_search", "")
    st.session_state.setdefault("slice_gap_low", "")
    st.session_state.setdefault("slice_gap_high", "")
    st.session_state.setdefault("association_state", "All US")
    st.session_state.setdefault("week", 1)
    st.session_state.setdefault("shown_week", 0)
    st.session_state.setdefault("banner", "")
    st.session_state.setdefault("banner_week", 0)
    st.session_state.setdefault("busy", False)
    st.session_state.setdefault("visit_id", "")
    st.session_state.setdefault("opened", [])
    st.session_state.setdefault("action_notes", {})
    st.session_state.setdefault("finished", False)
    st.session_state.setdefault("closed_summary", "")
    st.session_state.setdefault("closed_links", [])
    st.session_state.setdefault("closeout_note", "")
    st.session_state.setdefault("created_systems", [])
    st.session_state.setdefault("download_note", "")
    st.session_state.setdefault("download_week", 0)
    st.session_state.setdefault("last_reply", {})
    st.session_state.setdefault("talk_nonce", 0)
    st.session_state.setdefault("ledger_session", 0)
    st.session_state.setdefault("ledger_day", 0)
    if not str(st.session_state.visit_id).strip():
        import uuid

        st.session_state.visit_id = uuid.uuid4().hex
    st.session_state.visit_id = str(st.session_state.visit_id).strip()
    step = int(st.session_state.step)
    st.session_state.step = min(max(step, 0), len(STEPS) - 1)


def _apply(prompt: Prompt) -> None:
    if prompt.reset:
        st.session_state.focus_id = DEFAULT_FOCUS
        st.session_state.source_id = DEFAULT_SOURCE
        st.session_state.measure_id = measure_for(DEFAULT_FOCUS, DEFAULT_SOURCE)
        st.session_state.last_reply = {}
        st.session_state.shown_week = 0
        st.session_state.week = 1
        st.session_state.action_notes = {}
        st.session_state.scroll_token = int(st.session_state.get("scroll_token") or 0) + 1
    if prompt.focus_id:
        st.session_state.focus_id = prompt.focus_id
        source_id = prompt.source_id or st.session_state.source_id
        st.session_state.source_id = source_id
        st.session_state.measure_id = measure_for(prompt.focus_id, source_id)
    elif prompt.source_id:
        st.session_state.source_id = prompt.source_id
        st.session_state.measure_id = measure_for(
            st.session_state.focus_id,
            prompt.source_id,
        )
    if prompt.clear_slice:
        st.session_state.slice_state = "All"
        st.session_state.slice_search = ""
        st.session_state.slice_gap_low = ""
        st.session_state.slice_gap_high = ""
    if prompt.state is not None:
        st.session_state.slice_state = prompt.state
    if prompt.search is not None:
        st.session_state.slice_search = prompt.search
    if prompt.goto:
        st.session_state.step = step_index(prompt.goto)
    st.rerun()


def _prompt_row(prompts: list[Prompt]) -> None:
    if not prompts:
        return
    st.caption("Suggested next move")
    columns = st.columns(min(3, len(prompts)))
    for index, prompt in enumerate(prompts):
        selected = _prompt_selected(prompt)
        if columns[index % len(columns)].button(
            prompt.label,
            key=f"prompt-{prompt.id}",
            type="primary" if selected else "secondary",
        ):
            _apply(prompt)


def _prompt_selected(prompt: Prompt) -> bool:
    if prompt.focus_id and not prompt.source_id:
        return prompt.focus_id == st.session_state.focus_id
    if prompt.source_id and not prompt.focus_id:
        return prompt.source_id == st.session_state.source_id
    return False


def _go(delta: int) -> None:
    st.session_state.step = min(max(int(st.session_state.step) + delta, 0), len(STEPS) - 1)
    st.rerun()


def _banner() -> None:
    # A single HTML div was a flex item that refused to wrap, so the bar showed
    # only the end of the sentence. This paints the normal markdown block instead.
    st.markdown(
        """
        <style>
          .block-container { padding-top: 4.5rem; }
          div[data-testid="stMarkdown"]:has(.banner-mark) {
            background: #0B3A5B;
            color: #F7F5F2;
            padding: 0.85rem 1rem 1.35rem;
            border-radius: 6px;
            margin-bottom: 0.8rem;
          }
          div[data-testid="stMarkdown"]:has(.banner-mark) p {
            color: #F7F5F2;
            margin: 0;
            line-height: 1.5;
            white-space: normal;
          }
          .banner-mark { display: none; }
          [data-testid="stCaptionContainer"],
          [data-testid="stCaptionContainer"] p,
          [data-testid="stCaptionContainer"] span {
            color: #1C2830 !important;
            font-size: 1rem !important;
            line-height: 1.5 !important;
            opacity: 1 !important;
          }
          .block-container p { color: #1C2830; font-size: 1.1rem; line-height: 1.5; }
          button[kind="primary"],
          button[data-testid="stBaseButton-primary"],
          [data-testid="stFormSubmitButton"] button,
          [data-testid="stDownloadButton"] button,
          [data-testid="stLinkButton"] a,
          button[kind="primary"] p,
          button[kind="primary"] span,
          button[kind="primary"] div,
          button[data-testid="stBaseButton-primary"] p,
          button[data-testid="stBaseButton-primary"] span,
          button[data-testid="stBaseButton-primary"] div,
          [data-testid="stFormSubmitButton"] button p,
          [data-testid="stFormSubmitButton"] button span,
          [data-testid="stFormSubmitButton"] button div,
          [data-testid="stDownloadButton"] button p,
          [data-testid="stDownloadButton"] button span,
          [data-testid="stDownloadButton"] button div,
          [data-testid="stLinkButton"] a p,
          [data-testid="stLinkButton"] a span,
          [data-testid="stLinkButton"] a div,
          button[kind="primary"]:hover,
          button[kind="primary"]:hover p,
          button[kind="primary"]:hover span,
          button[kind="primary"]:focus,
          button[kind="primary"]:focus p,
          button[kind="primary"]:focus span,
          button[kind="primary"]:active,
          button[kind="primary"]:active p,
          button[kind="primary"]:active span,
          button[kind="primary"]:disabled,
          button[kind="primary"]:disabled p,
          button[kind="primary"]:disabled span,
          button[data-testid="stBaseButton-primary"]:hover,
          button[data-testid="stBaseButton-primary"]:hover p,
          button[data-testid="stBaseButton-primary"]:focus,
          button[data-testid="stBaseButton-primary"]:focus p,
          button[data-testid="stBaseButton-primary"]:active,
          button[data-testid="stBaseButton-primary"]:active p,
          button[data-testid="stBaseButton-primary"]:disabled,
          button[data-testid="stBaseButton-primary"]:disabled p,
          button[data-testid="stBaseButton-primary"]:disabled span,
          [data-testid="stFormSubmitButton"] button:hover,
          [data-testid="stFormSubmitButton"] button:hover p,
          [data-testid="stFormSubmitButton"] button:focus,
          [data-testid="stFormSubmitButton"] button:focus p,
          [data-testid="stFormSubmitButton"] button:active,
          [data-testid="stFormSubmitButton"] button:disabled,
          [data-testid="stFormSubmitButton"] button:disabled p,
          [data-testid="stDownloadButton"] button:hover,
          [data-testid="stDownloadButton"] button:hover p,
          [data-testid="stDownloadButton"] button:focus,
          [data-testid="stDownloadButton"] button:disabled,
          [data-testid="stDownloadButton"] button:disabled p,
          [data-testid="stLinkButton"] a:hover,
          [data-testid="stLinkButton"] a:hover p,
          [data-testid="stLinkButton"] a:focus,
          [data-testid="stLinkButton"] a:disabled,
          [data-testid="stLinkButton"] a:disabled span {
            color: #FFFFFF !important;
            background-color: #0B3A5B !important;
            opacity: 1 !important;
          }
        </style>
        """,
        unsafe_allow_html=True,
    )
def _render_copy(step_id: str) -> None:
    copy = guide_copy(
        step_id,
        st.session_state.focus_id,
        st.session_state.source_id,
        st.session_state.measure_id,
    )
    st.markdown(f"**What the agent is doing.** {copy['doing']}")
    st.markdown(f"**Why.** {copy['why']}")
    st.markdown(f"**What to look at.** {copy['look']}")


def _load_view():
    try:
        return _load(
            st.session_state.source_id,
            st.session_state.measure_id,
            _fingerprint(),
        ), None
    except Exception as exc:
        return None, public_text(str(exc))


def _data_error(message: str) -> None:
    del message
    st.error(visitor_data_message())


def _render_metrics(summary: dict, *, source_id: str, measure_id: str) -> None:
    noun = {"hrsa_uds": "Health centers", "cms_stars": "Contracts", "cdc_places": "Counties"}.get(
        source_id, "Places"
    )
    pooled_label = "People in the measure"
    if measure_id == "diabetes_poor_control":
        pooled_label = "Poor-control of diabetes patients"
    pooled = "—"
    if summary.get("pooled_numerator") is not None:
        pooled = (
            f"{int(round(float(summary['pooled_numerator']))):,} of "
            f"{int(round(float(summary['pooled_denominator']))):,}"
        )
    columns = st.columns(4)
    columns[0].metric(
        "National rate",
        _percent(summary["comparator"]) or "—",
        help="Percent. It stays the national figure when the table is filtered.",
    )
    columns[1].metric(f"{noun} with a rate", f"{summary['n_with_rate']} / {summary['n_entities']}")
    columns[2].metric(f"Worse by ≥ {summary['threshold_pp']:.0f} points", summary["n_worse"])
    columns[3].metric(pooled_label, pooled)


def _render_note(view: dict) -> None:
    note = view["note"]
    st.write(group_large_counts(note["text"]))
    if note["fidelity"]["ok"]:
        st.caption("Numbers checked against the source data.")
    else:
        st.warning("A number in the note did not match the source data.")


@st.cache_data(ttl=300, show_spinner=False)
def _recommendation(source_id: str, measure_id: str, fingerprint: str) -> dict:
    view = _load(source_id, measure_id, fingerprint)
    return recommendation_note(view["summary"], view["rows"], view["definition"])


def _direction(view: dict) -> str:
    return str(view.get("direction") or (view.get("summary") or {}).get("direction") or "")


def _focus_rows(rows: list[dict], limit: int = 5) -> list[dict]:
    return [row for row in rows if row.get("gap_pp") is not None][:limit]


def _rate_percent(row: dict) -> str:
    rate = row.get("rate")
    if rate is None:
        return ""
    return f"{float(rate) * 100:.1f}"


def _render_chart(rows: list[dict], *, direction: str = "") -> None:
    chosen = widest_rows(rows, limit=CHART_LIMIT)
    records = table_records(chosen)
    if not records:
        st.caption("No entity has a gap on this measure.")
        return
    if direction:
        for record, row in zip(records, chosen):
            good, bad = split_counts(row.get("numerator"), row.get("denominator"), direction)
            record["patients_on_measure"] = good
            record["patients_off_measure"] = bad
    frame = pd.DataFrame(records)
    frame["label"] = [chart_label(name, state) for name, state in zip(frame["name"], frame["state"])]
    import altair as alt

    low = min(0.0, float(frame["gap_pp"].min()))
    high = max(5.0, float(frame["gap_pp"].max()))
    axis = alt.Axis(labelLimit=0, labelColor="#1F2937", titleColor="#1F2937", labelFontSize=14, titleFontSize=16)
    tooltips = [
        alt.Tooltip("name:N", title="Name"),
        alt.Tooltip("state:N", title="State"),
        alt.Tooltip("rate_percent:Q", title="Rate (%)"),
        alt.Tooltip("gap_pp:Q", title="Gap vs national rate (points)"),
    ]
    if direction and "patients_off_measure" in frame.columns:
        tooltips.extend([
            alt.Tooltip("patients_on_measure:Q", title="Good control (patients)"),
            alt.Tooltip("patients_off_measure:Q", title="Poor control (patients)"),
        ])
    chart = (
        alt.Chart(frame)
        .mark_bar(color="#0B3A5B")
        .encode(
            x=alt.X(
                "gap_pp:Q",
                title="Points worse than the national rate",
                scale=alt.Scale(domain=[low, high], nice=False),
                axis=axis,
            ),
            y=alt.Y("label:N", sort="-x", title=None, axis=axis),
            tooltip=tooltips,
        )
        .properties(height=max(240, 56 * len(frame)))
    )
    st.altair_chart(chart, width="stretch")
    noun = "bar" if len(frame) == 1 else "bars"
    st.caption(
        f"{len(frame)} {noun}. Length is how many points worse than the national rate."
    )


def _count_records(rows: list[dict], direction: str) -> list[dict]:
    records = []
    for row in rows:
        good, bad = split_counts(row.get("numerator"), row.get("denominator"), direction)
        gap = row.get("gap_pp")
        records.append({
            "Name": row.get("entity_name") or row.get("name") or "",
            "State": row.get("state") or "",
            "Rate (%)": _rate_percent(row),
            "Good control (patients)": good,
            "Poor control (patients)": bad,
            "Gap (points)": None if gap is None else round(float(gap), 1),
        })
    return records


def _render_count_table(rows: list[dict], direction: str) -> None:
    records = _count_records(rows, direction)
    if not records:
        return
    st.dataframe(pd.DataFrame(records), width="stretch", hide_index=True)


def _render_volume_chart(rows: list[dict], direction: str) -> None:
    records = []
    for row in rows:
        good, bad = split_counts(row.get("numerator"), row.get("denominator"), direction)
        if bad is None:
            continue
        records.append({
            "name": row.get("entity_name") or "",
            "state": row.get("state") or "",
            "label": chart_label(str(row.get("entity_name") or ""), str(row.get("state") or "")),
            "patients_off_measure": bad,
            "patients_on_measure": good,
            "rate_percent": _rate_percent(row),
            "gap_pp": None if row.get("gap_pp") is None else round(float(row["gap_pp"]), 1),
        })
    if not records:
        st.caption("This file does not include patient counts. The work list is the percentage gaps.")
        _render_chart(rows)
        return
    frame = pd.DataFrame(records)
    import altair as alt

    axis = alt.Axis(labelLimit=0, labelColor="#1F2937", titleColor="#1F2937", labelFontSize=14, titleFontSize=16)
    chart = (
        alt.Chart(frame)
        .mark_bar(color="#0B3A5B")
        .encode(
            x=alt.X("patients_off_measure:Q", title="Poor control (patients)", axis=axis),
            y=alt.Y("label:N", sort="-x", title=None, axis=axis),
            tooltip=[
                alt.Tooltip("name:N", title="Name"),
                alt.Tooltip("rate_percent:N", title="Rate (%)"),
                alt.Tooltip("patients_on_measure:Q", title="Good control (patients)"),
                alt.Tooltip("patients_off_measure:Q", title="Poor control (patients)"),
                alt.Tooltip("gap_pp:Q", title="Gap (points)"),
            ],
        )
        .properties(height=max(240, 56 * len(frame)))
    )
    st.altair_chart(chart, width="stretch")
    noun = "bar" if len(frame) == 1 else "bars"
    st.caption(f"{len(frame)} {noun}. Length is poor control (patients).")


def _render_table(rows: list[dict], *, source_id: str, measure_id: str) -> None:
    titles = column_titles(source_id, measure_id)
    frame = pd.DataFrame(table_records(rows))
    keep = [key for key in titles if key in frame.columns]
    frame = frame[keep].rename(columns=titles)
    st.dataframe(frame, width="stretch", hide_index=True)
    file_name = "care_gap_table.csv"
    noun = _row_noun(source_id, len(frame))
    download, note = st.columns([1, 2])
    with download:
        st.download_button(
            "Download this table",
            frame.to_csv(index=False).encode(),
            file_name=file_name,
            mime="text/csv",
            on_click=_mark_download,
            args=(file_name,),
        )
    with note:
        st.caption(f"Saves {file_name} with the {len(frame)} {noun} shown above.")
    _show_download_note()


def _row_noun(source_id: str, count: int) -> str:
    if source_id == "cms_stars":
        word = "contract"
    elif source_id == "cdc_places":
        word = "county"
    else:
        word = "health center"
    return word if count == 1 else f"{word}s"


def _render_connections() -> None:
    st.subheader("Required connections")
    st.caption(
        "Asana holds the work plan, Salesforce holds the org, and Tableau Public holds the viz. "
        "Week 3 can add one task for this visit. This list shows the owner plan and this visit's tasks."
    )
    gaps = credential_gaps()
    if gaps:
        st.error(visitor_connections_note())
    for row in _probes(_integration_fingerprint(), str(st.session_state.get("visit_id") or "")):
        if row["ok"]:
            st.success(public_text(row["summary"]))
            if row.get("url"):
                st.link_button(row.get("link_label") or row["system"], row["url"])
            if row.get("tasks"):
                st.dataframe(
                    [
                        {"name": task["name"], "status": "complete" if task["completed"] else "open"}
                        for task in row["tasks"]
                    ],
                    width="stretch",
                    hide_index=True,
                )
        else:
            st.error(public_text(f"{row['system']}: {row['summary']}"))


def _render_source(view: dict) -> None:
    source = view["source"]
    if not source:
        return
    st.subheader("Source")
    st.markdown(f"**{source['title']}**")
    st.write(source["publisher"])
    st.write(f"Vintage: {source['vintage']}. Retrieved {source['retrieved_on']}. Rows loaded: {source['row_count']}.")
    st.write(source["notes"])
    st.write(source["license"])
    if source.get("source_url"):
        st.link_button("Open the source file", source["source_url"])
    st.markdown(f"[File]({source['source_url']})")


def _hrsa_note(source_id: str, measure_id: str) -> None:
    if source_id != "hrsa_uds":
        return
    note = visitor_count_note(measure_id)
    if note:
        st.info(note)


def _optional_float(text: str) -> float | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def _slice_controls(rows: list[dict]) -> tuple[str, float | None, float | None]:
    """State plus a gap range. An empty box is the actual minimum or maximum."""
    del rows
    left, mid, right = st.columns(3)
    with left:
        st.text_input("State code", key="slice_state")
    with mid:
        st.text_input("Gap vs national, low", key="slice_gap_low")
    with right:
        st.text_input("Gap vs national, high", key="slice_gap_high")
    typed = str(st.session_state.slice_state or "").strip().upper()
    state = "All" if typed in {"", "ALL"} else typed
    return (
        state,
        _optional_float(st.session_state.slice_gap_low),
        _optional_float(st.session_state.slice_gap_high),
    )


def _render_guided() -> None:
    step = STEPS[int(st.session_state.step)]
    st.progress((int(st.session_state.step) + 1) / len(STEPS))
    st.caption(f"Step {int(st.session_state.step) + 1} of {len(STEPS)} — {step.title}")
    pills = st.columns(len(STEPS))
    for index, item in enumerate(STEPS):
        if pills[index].button(
            f"{index + 1}. {item.short}",
            key=f"step-{item.id}",
            type="primary" if index == st.session_state.step else "secondary",
        ):
            st.session_state.step = index
            st.rerun()

    st.subheader(step.title)
    _render_copy(step.id)
    needs_rows = step.id in {"national", "gaps", "slice", "check", "outcome"}
    view = None
    rows: list[dict] = []
    if needs_rows:
        view, error = _load_view()
        if error or view is None:
            _data_error(error or "The measure did not load.")
        else:
            rows = view["rows"]
            _render_step_body(step.id, view, rows)
    else:
        _render_step_body(step.id, None, rows)

    # Actions that set a widget value have to run before that widget exists.
    # National, file, and brief prompts do not touch slice widgets. Gap prompts
    # do, and they are drawn above the slice widgets on the next run.
    if step.id != "slice":
        _prompt_row(prompts_for(
            step.id,
            focus_id=st.session_state.focus_id,
            source_id=st.session_state.source_id,
            rows=rows,
        ))

    left, _, right = st.columns([1, 2, 1])
    with left:
        if st.session_state.step > 0 and st.button("Back", width="stretch"):
            _go(-1)
    with right:
        if st.session_state.step < len(STEPS) - 1 and st.button("Next", type="primary", width="stretch"):
            _go(1)


def _render_step_body(step_id: str, view: dict | None, rows: list[dict]) -> None:
    focus = FOCUSES[st.session_state.focus_id]
    if step_id == "brief":
        st.write(
            "You are walking a care-gap question the way a hiring manager would. "
            "Patient charts are not public. The agent will read one free file "
            "and compute every rate and every gap."
        )
        st.write(focus["blurb"])
        return
    if step_id == "file":
        st.write(SOURCE_SHORT[st.session_state.source_id])
        meta = catalog.SOURCES[st.session_state.source_id]
        st.write(meta["notes"])
        return
    if view is None:
        return
    summary = view["summary"]
    measure_id = st.session_state.measure_id
    source_id = st.session_state.source_id
    if step_id == "national":
        st.subheader(view["definition"]["measure_label"])
        _hrsa_note(source_id, measure_id)
        _render_metrics(summary, source_id=source_id, measure_id=measure_id)
        _render_note(view)
        return
    if step_id == "gaps":
        _render_chart(rows)
        return
    if step_id == "slice":
        _prompt_row(prompts_for(
            "slice",
            focus_id=st.session_state.focus_id,
            source_id=source_id,
            rows=rows,
        ))
        state, gap_low, gap_high = _slice_controls(rows)
        search = str(st.session_state.get("slice_search") or "")
        shown = filter_rows(rows, state=state, search=search, gap_low=gap_low, gap_high=gap_high)
        if state != "All" or search.strip() or gap_low is not None or gap_high is not None:
            st.caption("The national rate stays the same. This table is the slice you picked.")
        if not shown:
            st.info("No rows match this slice.")
        _render_table(shown, source_id=source_id, measure_id=measure_id)
        return
    if step_id == "check":
        _hrsa_note(source_id, measure_id)
        _render_note(view)
        _render_source(view)
        return
    if step_id == "outcome":
        note = _recommendation(source_id, measure_id, _fingerprint())
        worst = next((row for row in rows if row.get("gap_pp") is not None), None)
        columns = st.columns(3)
        columns[0].metric("Entities to review", summary["n_worse"])
        columns[1].metric("Start with", (worst or {}).get("entity_name") or "—")
        gap = None if worst is None else round(float(worst["gap_pp"]), 1)
        columns[2].metric("Gap (points)", "—" if gap is None else gap)
        st.write(note["text"])
        if note["fidelity"]["ok"]:
            st.caption("Numbers checked against the source data.")
        else:
            st.warning("A number in the note did not match the source data.")
        _render_connections()


def _visit() -> Visit:
    return Visit(str(st.session_state.visit_id), owner=False)


def _day_ledger_file():
    from care_ops_agent.config import load_settings
    from care_ops_agent.visits import day_ledger_path

    return day_ledger_path(load_settings().out_dir)


def _ledger() -> Ledger:
    from care_ops_agent.visits import read_day_creates, utc_today

    return Ledger(
        int(st.session_state.ledger_session),
        read_day_creates(_day_ledger_file(), utc_today()),
    )


def _store_ledger(ledger: Ledger) -> None:
    from care_ops_agent.visits import utc_today, write_day_creates

    st.session_state.ledger_session = ledger.session_creates
    write_day_creates(_day_ledger_file(), utc_today(), ledger.day_creates)


def _opened() -> list[Tracked]:
    rows = []
    allow = seed_keys(os.environ.get("ASANA_SEED_GIDS", "")) | seed_keys(os.environ.get("SF_SEED_IDS", ""))
    for item in st.session_state.opened:
        key = str(item.get("key") or "")
        rows.append(Tracked(
            str(item.get("system") or ""),
            key,
            str(item.get("name") or ""),
            str(item.get("session_id") or ""),
            None,
            seed=key in allow,
            url=str(item.get("url") or ""),
        ))
    return rows


def _remember(record: Tracked) -> None:
    st.session_state.opened.append({
        "system": record.system,
        "key": record.key,
        "name": record.name,
        "session_id": record.session_id,
        "url": record.url,
    })
    created = [str(item) for item in st.session_state.created_systems]
    if record.system not in created:
        created.append(record.system)
    st.session_state.created_systems = created


def _say(text: str) -> None:
    st.session_state.banner = safe_prose(text) or public_text(text)
    st.session_state.banner_week = int(st.session_state.week)


def _remember_note(slot: str, text: str) -> None:
    notes = dict(st.session_state.action_notes)
    notes[slot] = safe_prose(text) or public_text(text)
    st.session_state.action_notes = notes


def _has_open(system: str) -> bool:
    visit = str(st.session_state.visit_id)
    return any(
        str(item.get("system")) == system and str(item.get("session_id") or "") == visit
        for item in st.session_state.opened
    )


def _show_note(slot: str) -> None:
    text = (st.session_state.action_notes or {}).get(slot) or ""
    if not text and slot in {"asana", "salesforce"} and _has_open(slot):
        text = opened_task_message("Asana" if slot == "asana" else "Salesforce")
    if text:
        st.info(text)


def _run_action(label: str, slot: str, fn) -> None:
    if not st.button(label, disabled=bool(st.session_state.busy), key=f"act-{label}"):
        return
    st.session_state.busy = True
    try:
        with st.spinner(label):
            _remember_note(slot, fn())
    except VisitError as exc:
        _remember_note(slot, str(exc))
    except Exception as exc:
        from care_ops_agent.crm.client import SalesforceNotConfigured

        if slot.startswith("salesforce") and isinstance(exc, SalesforceNotConfigured):
            _remember_note(slot, "Salesforce is not connected, so no task was created.")
        else:
            _remember_note(slot, "That action did not finish. Nothing else was changed.")
    finally:
        st.session_state.busy = False
    st.rerun()


def _asana_client():
    from care_ops_agent.pm.asana import LiveAsanaClient

    return LiveAsanaClient(
        os.environ["ASANA_ACCESS_TOKEN"].strip(),
        os.environ["ASANA_WORKSPACE_GID"].strip(),
    )


def _add_asana(title: str) -> str:
    if not asana_ready():
        return visitor_unavailable("Asana")
    from care_ops_agent.pm.asana import PROJECT_NAME

    client = _asana_client()
    project = client.find_project(PROJECT_NAME)
    if project is None:
        return "Asana is connected, and the Care-gap work plan project is not there yet. Nothing was created."
    ledger = _ledger()
    record = open_asana(
        _visit(),
        ledger,
        client,
        str(project["gid"]),
        title,
        seed_keys(os.environ.get("ASANA_SEED_GIDS", "")),
    )
    _store_ledger(ledger)
    _remember(record)
    return opened_task_message("Asana")


def _salesforce_client():
    from care_ops_agent.crm.client import LOGIN_URL, LiveSalesforceClient

    return LiveSalesforceClient(
        username=os.environ["SF_USERNAME"].strip(),
        password=os.environ["SF_PASSWORD"].strip(),
        security_token=os.environ["SF_SECURITY_TOKEN"].strip(),
        client_id=os.environ["SF_CLIENT_ID"].strip(),
        client_secret=os.environ["SF_CLIENT_SECRET"].strip(),
        login_url=os.environ.get("SF_LOGIN_URL", LOGIN_URL).strip() or LOGIN_URL,
    )


def _asana_board_url() -> str:
    if not asana_ready():
        return ""
    from care_ops_agent.pm.asana import PROJECT_NAME, project_url

    try:
        project = _asana_client().find_project(PROJECT_NAME)
    except Exception:
        return ""
    if not project:
        return ""
    return project_url(project)


def _add_salesforce(title: str) -> str:
    if not salesforce_ready():
        return "Salesforce is not connected, so no task was created."
    client = _salesforce_client()
    ledger = _ledger()
    record = open_salesforce(
        _visit(),
        ledger,
        client,
        title,
        seed_keys(os.environ.get("SF_SEED_IDS", "")),
    )
    _store_ledger(ledger)
    _remember(record)
    return opened_task_message("Salesforce")


def _remember_closed(record: Tracked) -> None:
    if not str(record.url or "").startswith("https://"):
        return
    links = list(st.session_state.closed_links or [])
    links.append({"system": record.system, "url": record.url})
    st.session_state.closed_links = links


def _drop_opened(records: list[Tracked]) -> None:
    closed_keys = {record.key for record in records}
    st.session_state.opened = [
        item for item in st.session_state.opened if str(item.get("key") or "") not in closed_keys
    ]


def _close_records(records: list[Tracked]) -> str:
    if not records:
        return "This visit has not opened a record yet."
    if any(record.system == "asana" for record in records) and not asana_ready():
        return visitor_unavailable("Asana", done="closed")
    if any(record.system != "asana" for record in records) and not salesforce_ready():
        return visitor_unavailable("Salesforce", done="closed")
    visit = _visit()
    ledger = _ledger()
    closed: list[str] = []
    for record in records:
        client = _asana_client() if record.system == "asana" else _salesforce_client()
        close_one(record, visit, ledger, client, resolve=True)
        _remember_closed(record)
        closed.append(record.system)
    _drop_opened(records)
    notes = dict(st.session_state.action_notes or {})
    for system in closed:
        notes.pop(system, None)
    st.session_state.action_notes = notes
    sentence = closed_sentence(closed)
    st.session_state.closed_summary = sentence
    return sentence


def _resolve() -> str:
    return _close_records(_opened())


def _close_salesforce() -> str:
    records = [record for record in _opened() if record.system == "salesforce"]
    if not records:
        return "This visit has not opened a Salesforce task."
    return _close_records(records)


def _render_links(items: list[dict], *, closed: bool) -> None:
    verb = "closed" if closed else "open"
    for item in items:
        url = str(item.get("url") or "")
        if not url.startswith("https://"):
            continue
        system = str(item.get("system") or "")
        label = {"asana": "Asana", "salesforce": "Salesforce"}.get(system, system or "task")
        st.link_button(f"View the {verb} {label} task", url)


def _render_open_links(system: str) -> None:
    visit = str(st.session_state.visit_id)
    items = [
        item
        for item in st.session_state.opened
        if str(item.get("system")) == system and str(item.get("session_id") or "") == visit
    ]
    _render_links(items, closed=False)


def _render_closed_links() -> None:
    _render_links(list(st.session_state.closed_links or []), closed=True)


def _bars_as_rows(bars: list[dict]) -> list[dict]:
    rows = []
    for bar in bars:
        rate = bar.get("rate_percent")
        rows.append({
            "entity_name": bar.get("name") or "",
            "state": bar.get("state") or "",
            "gap_pp": bar.get("gap_pp"),
            "rate": None if rate is None else float(rate) / 100.0,
        })
    return rows


def _week_facts(view: dict, week: int) -> dict:
    open_tasks = sum(
        1
        for item in st.session_state.opened
        if str(item.get("session_id") or "") == str(st.session_state.visit_id)
    )
    facts = agent_facts(
        week,
        view.get("summary"),
        view.get("rows"),
        view.get("definition"),
        open_tasks=open_tasks,
    )
    facts["direction"] = str(view.get("direction") or (view.get("summary") or {}).get("direction") or "")
    if week == 4:
        facts["tableau_linked"] = 1 if configured_tableau_url() else 0
    return facts


def _week_reply(
    view: dict,
    week: int,
    question: str = "",
    *,
    revealed: bool,
    table_rows: list[dict] | None = None,
    state: str = "",
    search: str = "",
) -> dict:
    return agent_turn(
        week,
        _week_facts(view, week),
        question,
        revealed=revealed,
        rows=view.get("rows"),
        table_rows=table_rows,
        state=state,
        search=search,
    )


def _chart_rows(view: dict, week: int, *, revealed: bool) -> list[dict]:
    context = page_context(
        _week_facts(view, week),
        view.get("rows"),
        revealed=revealed,
        limit=5 if week >= 2 else CHART_LIMIT,
        hide_worst=week == 1,
    )
    return _bars_as_rows(context["chart"]["bars"])


def _render_gap_table(rows: list[dict]) -> None:
    frame = pd.DataFrame(table_records(rows))
    if frame.empty:
        return
    keep = [key for key in ("name", "state", "rate_percent", "gap_pp") if key in frame.columns]
    st.dataframe(frame[keep], width="stretch", hide_index=True)


def _render_week_body(week: int, view: dict) -> None:
    rows = view["rows"]
    summary = view["summary"]
    if week == 1:
        st.subheader(view["definition"]["measure_label"])
        _hrsa_note(st.session_state.source_id, st.session_state.measure_id)
        _render_metrics(
            summary,
            source_id=st.session_state.source_id,
            measure_id=st.session_state.measure_id,
        )
        _render_note(view)
        state, gap_low, gap_high = _slice_controls(rows)
        shown = filter_rows(rows, state=state, gap_low=gap_low, gap_high=gap_high)
        _render_chart(shown)
        _render_table(shown, source_id=st.session_state.source_id, measure_id=st.session_state.measure_id)
        return
    if week == 2:
        _render_patient_week(view)
        return
    if week == 3:
        _render_attribute_week(view)
        return
    if week == 4:
        _render_tableau_week(view)
        return
    _run_action("Resolve this visit", "resolve", _resolve)
    with st.container():
        _show_note("resolve")
    _render_closed_links()
    if st.button("Finish the story", type="primary", key="finish-story"):
        st.session_state.finished = True
        if not st.session_state.closed_summary:
            st.session_state.closed_summary = "No tasks from this visit were closed."
        _clear_banner()
        st.rerun()


def _render_patient_week(view: dict) -> None:
    rows = view["rows"]
    direction = _direction(view)
    gapped = [row for row in rows if row.get("gap_pp") is not None]
    ranked = _ranked_by_poor_control(gapped, direction)
    if ranked:
        gap_leader = max(gapped, key=lambda row: float(row["gap_pp"]))
        leader = ranked[0]
        st.write(volume_insight(
            str(gap_leader.get("entity_name") or ""),
            str(leader.get("entity_name") or ""),
            split_counts(leader.get("numerator"), leader.get("denominator"), direction)[1],
            _rate_percent(leader),
        ))
        shown = ranked[:CHART_LIMIT]
        _render_volume_chart(shown, direction)
        _render_count_table(shown, direction)
    else:
        st.caption("No place has a patient count on this measure.")
    summary = view.get("summary") or {}
    national = summary.get("comparator")
    severity = state_severity(
        gapped,
        direction=direction,
        national=None if national is None else float(national),
    )
    st.subheader("Severity by state")
    st.caption(
        "Each state is a pooled rate against the national rate, with a Wilson interval and "
        "shrinkage toward that national rate. The rank is Cohen's h on the shrunk rate. "
        "This is not an ANOVA."
    )
    if severity:
        frame = pd.DataFrame(severity)
        frame["flags"] = frame["flags"].map(lambda flags: ", ".join(flags))
        st.dataframe(frame, width="stretch", hide_index=True)
        notes = [item for item in severity if item.get("flags")]
        if notes:
            st.write(
                "Assumption notes: "
                + "; ".join(f"{item['state']} ({', '.join(item['flags'])})" for item in notes)
                + ". Small N, few centers, missing rates, and uneven center size change how much to trust a rank."
            )
    else:
        st.write("Severity needs a national rate and at least one state with counts.")
    st.caption(
        "Ask the agent: which state has the worst care gap after accounting for how many patients it has?"
    )
    if int(st.session_state.shown_week) >= 2:
        review = table_records(ranked[:CHART_LIMIT] if ranked else [])
        st.subheader("Work products")
        st.write(work_products_sentence(len(review)))
        st.download_button(
            "Download the Excel review",
            table_xlsx(
                review,
                title=view["definition"]["measure_label"],
                source_id=st.session_state.source_id,
                measure_id=st.session_state.measure_id,
            ),
            file_name="care_gap_review.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    board = _asana_board_url()
    if board:
        st.link_button("Open the Asana board", board)
    elif asana_ready():
        st.write("Asana is connected, and the Care-gap work plan board is not there yet.")
    title = view["definition"]["measure_label"]
    _run_action("Add an Asana task", "asana", lambda: _add_asana(title))
    _show_note("asana")
    _render_open_links("asana")
    _run_action("Add a Salesforce task", "salesforce", lambda: _add_salesforce(title))
    _show_note("salesforce")
    _render_open_links("salesforce")
    if _has_open("salesforce"):
        _run_action("Close the Salesforce task", "salesforce-close", _close_salesforce)
        _show_note("salesforce-close")
    _render_closed_links()


def _selected_association_state() -> str:
    chosen = str(st.session_state.get("association_state") or "All US").strip()
    if chosen.casefold() in {"", "all", "all us", "us"}:
        return ""
    return chosen.upper()


def _association_table(effects: list[dict]) -> None:
    frame = pd.DataFrame(effects)
    order = [column for column in ("label", "correlation", "strength", "centers", "state") if column in frame.columns]
    st.dataframe(frame[order], width="stretch", hide_index=True)


def _render_attribute_week(view: dict) -> None:
    from care_ops_agent.public.analysis import CORRELATION_NOTE

    rows = view["rows"]
    codes = sorted({
        str(row.get("state") or "").strip().upper()
        for row in rows
        if str(row.get("state") or "").strip()
    })
    options = ["All US", *codes]
    if str(st.session_state.get("association_state") or "All US") not in options:
        st.session_state.association_state = "All US"
    st.selectbox("State", options, key="association_state")
    state = _selected_association_state()
    st.write("These figures are associations. They are not causes.")
    st.write(
        "Rural or urban is the service-area population. "
        "Location type is permanent, seasonal, or mobile, which is a different fact."
    )
    st.write(CORRELATION_NOTE)
    effects = attribute_effects(rows, state=state)
    if state:
        st.subheader(f"Associations in {state}")
    else:
        st.subheader("Associations for all US")
    if effects:
        _association_table(effects)
        return
    loaded = any(row.get("attributes") for row in rows)
    if state and loaded:
        st.write(f"{state} does not have enough centers with this attribute to rank an effect.")
    elif loaded:
        st.write("There are not enough centers to rank a national association.")
    else:
        st.write("Center attributes are not loaded, so this page cannot rank them yet.")


def _render_tableau_week(view: dict) -> None:
    rows = view["rows"]
    direction = _direction(view)
    measure = str((view.get("definition") or {}).get("measure_label") or "")
    comparator = (view.get("summary") or {}).get("comparator")
    st.download_button(
        "Download the Tableau Public extract",
        public_walkthrough_extract(
            rows,
            measure=measure,
            direction=direction,
            comparator=None if comparator is None else float(comparator),
        ).encode(),
        file_name="care_gap_tableau.csv",
        mime="text/csv",
    )
    st.write(
        "Publish the CSV at Tableau Public. Give State the geographic role State/Province, "
        "draw a filled map, and filter on gap issue, severity, payer, race, age, and rural or urban. "
        "The build steps are in docs/samples/tableau/README.md."
    )
    tableau = configured_tableau_url()
    if tableau:
        st.link_button("Open the Tableau Public chart", tableau)
        embed = getattr(st, "iframe", None) or st.components.v1.iframe
        embed(tableau_embed_url(tableau), height=520)
    else:
        st.write(tableau_unlinked_message())


def _mark_download(file_name: str) -> None:
    st.session_state.download_note = f"Started {file_name}."
    st.session_state.download_week = int(st.session_state.week)


def _show_download_note() -> None:
    note = str(st.session_state.get("download_note") or "")
    if note and int(st.session_state.get("download_week") or 0) == int(st.session_state.week):
        st.caption(note)


def _clear_banner() -> None:
    st.session_state.banner = ""
    st.session_state.banner_week = 0
    st.session_state.action_notes = {}
    st.session_state.download_note = ""
    st.session_state.download_week = 0


def _ranked_by_poor_control(rows: list[dict], direction: str) -> list[dict]:
    """Every row that has a gap and a patient count, widest caseload first."""
    scored: list[tuple[float, dict]] = []
    for row in rows:
        if row.get("gap_pp") is None:
            continue
        _good, bad = split_counts(row.get("numerator"), row.get("denominator"), direction)
        if bad is None:
            continue
        scored.append((float(bad), row))
    scored.sort(key=lambda item: -item[0])
    return [row for _bad, row in scored]


def _return_to_week_one() -> None:
    summary = str(st.session_state.closed_summary or "").strip()
    st.session_state.closeout_note = closeout_sentence(summary)
    st.session_state.shown_week = max(int(st.session_state.shown_week), 4)
    st.session_state.week = 1
    st.rerun()


def _render_focus(rows: list[dict]) -> None:
    """Five names and their gaps. Week 1 already showed the longer bar chart."""
    records = table_records(widest_rows(rows, limit=5))
    if not records:
        st.write("No place has a gap on this measure.")
        return
    worst = records[0]
    where = f" in {worst['state']}" if worst.get("state") else ""
    st.write(
        f"What's new: these are the five furthest behind, not the longer week 1 list. "
        f"{worst['name']}{where} is first, {worst['gap_pp']} points worse than the national rate."
    )
    for record in records:
        state = f" ({record['state']})" if record.get("state") else ""
        st.write(f"**{record['name']}**{state}: {record['gap_pp']} points")


def _render_finish() -> None:
    created = [str(item) for item in st.session_state.created_systems]
    visit = str(st.session_state.visit_id)
    still_open = {
        str(item.get("system"))
        for item in st.session_state.opened
        if str(item.get("session_id") or "") == visit
    }
    st.subheader("You finished the five weeks")
    st.write(
        "You looked at the widest gaps, the patients in poor control, "
        "the attributes tied to those gaps, and the Tableau extract."
    )
    if created and not still_open:
        st.write("You opened a task for this visit and then closed it. The owner's list was left as it is.")
    elif created:
        st.write("You opened a task for this visit. It is still open.")
    else:
        st.write("No task was opened, and no task from this visit was closed.")
    st.write("Next, read how the measures are built, or look at the source.")
    st.link_button("Academy", "https://neelsrejan.github.io/care-ops-agent/")
    st.link_button("Source repository", "https://github.com/neelsrejan/care-ops-agent")


def _week1_reply(
    view: dict,
    question: str = "",
    *,
    revealed: bool = True,
    table_rows: list[dict] | None = None,
    state: str = "",
    search: str = "",
) -> dict:
    return _week_reply(
        view,
        1,
        question,
        revealed=revealed,
        table_rows=table_rows,
        state=state,
        search=search,
    )


def _remember_week1(
    view: dict,
    question: str,
    *,
    shown: bool,
    table_rows: list[dict] | None = None,
    state: str = "",
    search: str = "",
) -> None:
    result = _week1_reply(
        view,
        question,
        revealed=shown,
        table_rows=table_rows,
        state=state,
        search=search,
    )
    st.session_state.last_reply = {
        "week": 1,
        "user_text": question,
        "shown": shown,
        **result,
    }


def _take_week1_message(
    view: dict,
    question: str,
    *,
    shown: bool,
    table_rows: list[dict] | None = None,
    state: str = "",
    search: str = "",
) -> None:
    text = str(question or "").strip()
    if not text:
        return
    reveal = shown or insight_matches(text, view.get("rows"))
    if reveal and not shown:
        st.session_state.shown_week = max(int(st.session_state.shown_week), 1)
    _remember_week1(view, text, shown=reveal, table_rows=table_rows, state=state, search=search)


def _visit_open_tasks() -> int:
    visit = str(st.session_state.visit_id)
    return sum(
        1
        for item in st.session_state.opened
        if str(item.get("session_id") or "") == visit
    )


def _store_talk(view: dict, week: int, question: str, *, shown: bool, table_rows=None, state: str = "", search: str = "") -> None:
    text = str(question or "").strip()
    if not text:
        return
    reveal = shown or reveal_on_insight(
        week,
        text,
        view.get("rows"),
        state=state,
        open_tasks=_visit_open_tasks(),
    )
    opened_now = reveal and not shown
    if opened_now and int(week) != 5:
        st.session_state.shown_week = max(int(st.session_state.shown_week), week)
    result = _week_reply(
        view,
        week,
        text,
        revealed=reveal,
        table_rows=table_rows,
        state=state,
        search=search,
    )
    if opened_now and int(week) in {3, 4}:
        body = str(result.get("text") or "")
        if body and not body.lower().startswith("yes"):
            result = {**result, "text": f"Yes. {body}"}
    st.session_state.last_reply = {"week": week, "user_text": text, "shown": reveal, **result}
    if opened_now and int(week) == 5:
        _return_to_week_one()


def _render_week1_talk(
    view: dict,
    *,
    shown: bool,
    table_rows: list[dict] | None = None,
    state: str = "",
    search: str = "",
    week: int = 1,
) -> None:
    st.subheader("Talk to the agent")
    st.caption("Type a question, or type what you think is going on. The reply uses the chart and the table.")
    nonce = int(st.session_state.talk_nonce)
    with st.form(f"talk-form-{week}", clear_on_submit=True):
        message = st.text_input("Your question or insight", key=f"talk-{week}-{nonce}")
        submitted = st.form_submit_button("Tell the agent", type="primary")
    if submitted and str(message or "").strip():
        _store_talk(view, week, str(message), shown=shown, table_rows=table_rows, state=state, search=search)
        st.session_state.talk_nonce = nonce + 1
        st.rerun()
    st.caption("Or try one of these.")
    for index, prompt in enumerate(example_prompts(week)):
        if st.button(prompt, key=f"ex-{week}-{index}"):
            _store_talk(view, week, prompt, shown=shown, table_rows=table_rows, state=state, search=search)
            st.rerun()
    last = st.session_state.last_reply or {}
    same_state = "shown" in last and bool(last.get("shown")) == bool(shown)
    if int(last.get("week") or 0) == week and last.get("text") and same_state:
        said = str(last.get("user_text") or "")
        if said and said != "Show me":
            st.markdown("**You asked.** " + said)
        st.markdown(str(last["text"]))
        st.caption(agent_caption(last))


def _render_gloss(spec) -> None:
    st.markdown("**What these words mean**")
    for term, meaning in spec.gloss:
        st.write(f"**{term}.** {meaning}")


def _render_week_one() -> None:
    """Week 1. The chart is on screen immediately. Show me reveals only the finding."""
    spec = WEEKS[0]
    st.progress(1 / 5)
    st.subheader("Week 1 of 5 — Find the gaps")
    if st.session_state.get("closeout_note"):
        st.info(str(st.session_state.closeout_note))
        _render_closed_links()
    st.write(spec.intro)
    if st.session_state.banner and int(st.session_state.banner_week) in (0, 1):
        st.info(st.session_state.banner)
    _render_gloss(spec)
    shown = int(st.session_state.shown_week) >= 1
    view, error = _load_view()
    if error or view is None:
        _data_error(error or "The measure did not load.")
    else:
        rows = view["rows"]
        st.subheader(view["definition"]["measure_label"])
        _hrsa_note(st.session_state.source_id, st.session_state.measure_id)
        _render_metrics(
            view["summary"],
            source_id=st.session_state.source_id,
            measure_id=st.session_state.measure_id,
        )
        state, gap_low, gap_high = _slice_controls(rows)
        shown_rows = filter_rows(rows, state=state, gap_low=gap_low, gap_high=gap_high)
        _render_chart(shown_rows)
        _render_table(shown_rows, source_id=st.session_state.source_id, measure_id=st.session_state.measure_id)
        _render_week1_talk(view, shown=shown, table_rows=shown_rows, state=state, search="")
    if st.button(spec.show_label, type="primary", key="show-1", disabled=shown):
        if view is None:
            return
        with st.spinner("The agent is reading this week's counts."):
            result = _week1_reply(view, revealed=True, table_rows=shown_rows, state=state, search="")
        st.session_state.last_reply = {
            "week": 1,
            "user_text": "Show me",
            "shown": True,
            **result,
        }
        st.session_state.shown_week = max(int(st.session_state.shown_week), 1)
        st.rerun()
    if not shown:
        st.caption("Press Show me to see this week's finding.")
    if st.button(spec.next_label, type="primary", key="week-next", disabled=not shown):
        _clear_banner()
        st.session_state.week = 2
        st.rerun()


def _sync_scroll_key(week: int) -> None:
    """Change the frame key when the week changes, so the scroll script runs again."""
    if st.session_state.get("scroll_week") != int(week):
        st.session_state.scroll_week = int(week)
        st.session_state.scroll_token = int(st.session_state.get("scroll_token") or 0) + 1


def _forget_notes_on_week_change(week: int) -> None:
    """A task note belongs to the week where the button was clicked."""
    if int(st.session_state.get("note_week") or 0) != int(week):
        st.session_state.action_notes = {}
        st.session_state.note_week = int(week)


def _scroll_to_top(week: int) -> None:
    """Scroll every parent container. Streamlit moves an inner scroller, not the window."""
    token = int(st.session_state.get("scroll_token") or 0)
    st.components.v1.html(
        f"""
<div id="week-scroll" data-week="{int(week)}" data-token="{token}"></div>
<script>
(function () {{
  function scrollAll() {{
    var windows = [];
    try {{ windows.push(window.parent); }} catch (err) {{}}
    try {{ windows.push(window.top); }} catch (err) {{}}
    windows.forEach(function (win) {{
      if (!win) return;
      try {{ win.scrollTo(0, 0); }} catch (err) {{}}
      var doc = null;
      try {{ doc = win.document; }} catch (err) {{}}
      if (!doc) return;
      try {{ if (doc.documentElement) doc.documentElement.scrollTop = 0; }} catch (err) {{}}
      try {{ if (doc.body) doc.body.scrollTop = 0; }} catch (err) {{}}
      [
        '[data-testid="stMain"]',
        '[data-testid="stAppViewContainer"]',
        "section.main",
        ".main"
      ].forEach(function (selector) {{
        var nodes = [];
        try {{ nodes = doc.querySelectorAll(selector); }} catch (err) {{ return; }}
        for (var i = 0; i < nodes.length; i++) {{
          try {{ nodes[i].scrollTop = 0; }} catch (err) {{}}
        }}
      }});
    }});
  }}
  scrollAll();
  [50, 250, 600, 1200].forEach(function (delay) {{
    setTimeout(scrollAll, delay);
  }});
}})();
</script>
""",
        height=0,
        width=0,
    )


def _render_weeks() -> None:
    if st.session_state.finished:
        _sync_scroll_key(0)
        _forget_notes_on_week_change(0)
        _scroll_to_top(0)
        _render_finish()
        return
    week = min(max(int(st.session_state.week), 1), 5)
    st.session_state.week = week
    _sync_scroll_key(week)
    _forget_notes_on_week_change(week)
    _scroll_to_top(week)
    if week == 1:
        _render_week_one()
        return
    if int(st.session_state.banner_week) not in (0, week):
        _clear_banner()
    spec = WEEKS[week - 1]
    st.progress(week / 5)
    st.subheader(f"Week {week} of 5 — {spec.title}")
    st.write(spec.intro)
    _render_gloss(spec)
    if st.session_state.banner and int(st.session_state.banner_week) == week:
        st.info(st.session_state.banner)
    shown = int(st.session_state.shown_week) >= week
    view, error = _load_view()
    if error or view is None:
        _data_error(error or "The measure did not load.")
        view = None
    else:
        _render_week_body(week, view)
        talk_state = _selected_association_state() if week == 3 else ""
        _render_week1_talk(view, shown=shown, week=week, state=talk_state)
    if view is not None and st.button(spec.show_label, type="primary", key=f"show-{week}", disabled=shown):
        if week == 5:
            _return_to_week_one()
            return
        with st.spinner("The agent is reading this week's counts."):
            reply_state = _selected_association_state() if week == 3 else ""
            result = _week_reply(view, week, spec.show_label, revealed=True, state=reply_state)
        st.session_state.last_reply = {"week": week, "user_text": "Show me", "shown": True, **result}
        st.session_state.shown_week = max(int(st.session_state.shown_week), week)
        st.rerun()
    if not shown:
        st.caption("Press Show me to see this week's finding.")
    if week > 1 and st.button("Back", key="week-back"):
        _clear_banner()
        st.session_state.week = week - 1
        st.rerun()
    if spec.next_label and st.button(spec.next_label, type="primary", key="week-next", disabled=not shown):
        _clear_banner()
        st.session_state.week = week + 1
        st.rerun()


def main() -> None:
    st.set_page_config(page_title="Care-gap walkthrough", layout="wide", initial_sidebar_state="auto")
    _apply_secrets()
    try:
        require_hosted_dsn()
    except HostedDatabaseRequired:
        st.error(visitor_data_message())
        st.stop()
    _init_state()
    _banner()
    st.title("Care-gap walkthrough")
    st.caption("Five weeks, from the public rates to the close-out.")
    _render_weeks()


if __name__ == "__main__":
    main()
