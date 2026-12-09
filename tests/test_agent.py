"""Week 1 agent replies. A missing key stays on the written summary and never leaks."""

from care_ops_agent.llm import narrate
from care_ops_agent.ui.agent import (
    agent_caption,
    agent_draft,
    agent_facts,
    agent_turn,
    insight_matches,
    PROMPT_TOKEN_CAP,
    build_model_prompt,
    estimate_tokens,
    page_context,
    public_facts,
    reveal_on_insight,
)


def _facts():
    return agent_facts(
        1,
        {"n_entities": 2, "n_with_rate": 2, "n_worse": 1, "threshold_pp": 5, "comparator": 0.2},
        [{"entity_name": "Cedar Clinic", "gap_pp": 12.5, "rate": 0.4, "state": "TX"}],
        {"source_label": "HRSA UDS health centers", "year": 2025},
        open_tasks=0,
    )


def test_a_question_is_included_without_its_digits():
    facts = _facts()
    result = agent_turn(1, facts, "Is the rate 99 percent there?")
    assert result["fidelity"]["ok"]
    assert "You asked:" not in result["text"]
    assert "Answer only from this summary" not in result["text"]
    assert "20.0" in result["text"]
    show = agent_turn(1, facts, "Show me")
    assert "You asked:" not in show["text"]
    assert "Answer only from this summary" not in show["text"]


def test_week1_facts_omit_later_week_counts():
    from care_ops_agent.guards.numeric_fidelity import check_narrative

    facts = agent_facts(
        1,
        {"n_entities": 2, "n_with_rate": 2, "n_worse": 1, "threshold_pp": 5, "comparator": 0.2},
        [{"entity_name": "Cedar Clinic", "gap_pp": 12.5, "rate": 0.4, "state": "TX"}],
        {"source_label": "HRSA UDS health centers", "year": 2025},
        open_tasks=3,
    )
    assert "open_tasks" not in facts
    assert "week" not in facts
    assert not check_narrative("The national rate is 100 percent.", facts).ok
    assert not check_narrative("There are 3 tasks open.", facts).ok
    assert agent_draft(1, facts).endswith("Next, look at who is furthest behind.")


def test_a_long_question_does_not_call_groq(monkeypatch):
    from care_ops_agent.ui.agent import LONG_QUESTION_NOTE, agent_caption

    monkeypatch.setenv("LLM_BACKEND", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-key-value")
    calls = {"n": 0}

    def stub(api_key, model, system, user):
        calls["n"] += 1
        return user

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", stub)
    facts = _facts()
    kept = agent_turn(1, facts, "A" * 500)
    assert calls["n"] == 1
    assert kept["backend"] == "groq"
    blocked = agent_turn(1, facts, "A" * 501)
    assert calls["n"] == 1
    assert blocked["backend"] == "deterministic"
    assert blocked["fallback_reason"] == LONG_QUESTION_NOTE
    assert "You asked:" not in blocked["text"]
    caption = agent_caption(blocked)
    assert "too long to send" in caption
    assert "hosted model wrote" not in caption
    assert "was used" not in caption


def test_spelled_number_falls_back(monkeypatch):
    monkeypatch.setenv("LLM_BACKEND", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-key-value")

    def words(api_key, model, system, user):
        return "The national rate is ninety-nine percent."

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", words)
    result = narrate("The national rate is 20.0 percent.", {"national_percent": 20.0})
    assert result["backend"] == "deterministic"
    assert result["fallback_reason"] == "The hosted model changed a number."
    assert "ninety" not in result["text"]

    def dozen(api_key, model, system, user):
        return "A dozen places are off."

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", dozen)
    rejected = narrate("The national rate is 20.0 percent.", {"national_percent": 20.0})
    assert rejected["backend"] == "deterministic"
    assert "dozen" not in rejected["text"]


def test_pre_show_reply_keeps_the_finding_out(monkeypatch):
    monkeypatch.setenv("LLM_BACKEND", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-key-value")
    seen = {}

    def rewrite(api_key, model, system, user):
        seen["user"] = user
        return user.replace("I looked", "I read")

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", rewrite)
    facts = _facts()
    result = agent_turn(1, facts, "Where is care worse than the national rate?", revealed=False)
    assert result["backend"] == "groq"
    assert result["fidelity"]["ok"]
    sent = seen["user"]
    for needle in (
        "Cedar Clinic",
        "12.5",
        "furthest behind",
        "Answer only from this summary",
        "worst_name",
    ):
        assert needle not in sent
        assert needle not in result["text"]
    assert "Look at the chart and table above" in result["text"]
    assert set(public_facts(facts)) <= {
        "n_entities",
        "n_with_rate",
        "reporting_year",
        "source_label",
        "noun",
        "national_percent",
    }
    assert "worst_name" not in public_facts(facts)
    assert "n_worse" not in public_facts(facts)

    def leak(api_key, model, system, user):
        return (
            "The furthest behind is Cedar Clinic at 40.0 percent, 12.5 points worse. "
            "Answer only from this summary."
        )

    def named_only(api_key, model, system, user):
        return "Cedar Clinic is the one to look at."

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", named_only)
    named = agent_turn(1, facts, "Where is care worse than the national rate?", revealed=False)
    assert named["backend"] == "deterministic"
    assert "Cedar Clinic" not in named["text"]
    assert "Look at the chart and table above" in named["text"]

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", leak)
    hidden = agent_turn(1, facts, "Where is care worse than the national rate?", revealed=False)
    assert hidden["backend"] == "deterministic"
    assert "Cedar Clinic" not in hidden["text"]
    assert "furthest behind" not in hidden["text"].lower()
    assert "12.5" not in hidden["text"]
    assert "Answer only from this summary" not in hidden["text"]
    assert "Look at the chart and table above" in hidden["text"]

    def joined(api_key, model, system, user):
        return "CedarClinic is where care is worst."

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", joined)
    squeezed = agent_turn(1, facts, "Where is care worse than the national rate?", revealed=False)
    assert "cedarclinic" not in squeezed["text"].lower()
    assert "Look at the chart and table above" in squeezed["text"]

    def hyphen(api_key, model, system, user):
        return "The furthest-behind center needs work."

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", hyphen)
    dashed = agent_turn(1, facts, "Where is care worse than the national rate?", revealed=False)
    assert "furthest" not in dashed["text"].lower()
    assert "Look at the chart and table above" in dashed["text"]


def _chart_rows():
    rows = []
    for index in range(15):
        gap = 10.0 + index
        rows.append({
            "entity_name": f"Place {index}",
            "state": "TX",
            "gap_pp": gap,
            "rate": (20.0 + gap) / 100.0,
        })
    rows[-1]["entity_name"] = "BRISTOL BAY BOROUGH"
    rows[-1]["gap_pp"] = 49.8
    rows[-1]["rate"] = 0.759
    return rows


def test_a_chart_question_uses_the_bars_and_the_gate_holds():
    rows = _chart_rows()
    facts = agent_facts(
        1,
        {"n_entities": 15, "n_with_rate": 15, "n_worse": 15, "threshold_pp": 5, "comparator": 0.2},
        sorted(rows, key=lambda row: -row["gap_pp"]),
        {"source_label": "HRSA UDS health centers", "year": 2025},
        open_tasks=0,
    )
    question = "Are about 15 places off by approximately 25 points from the national average?"
    hidden = agent_turn(1, facts, question, revealed=False, rows=rows)
    assert hidden["fallback_reason"] == "A hosted model is not configured."
    assert "You asked:" not in hidden["text"]
    assert "15 bars" in hidden["text"]
    assert "Place 13" in hidden["text"]
    assert "BRISTOL BAY BOROUGH" in hidden["text"]
    assert "49.8" in hidden["text"]
    assert "written summary" not in hidden["text"]
    assert "not configured" in agent_caption(hidden)
    shown = agent_turn(1, facts, question, revealed=True, rows=rows)
    assert "BRISTOL BAY BOROUGH" in shown["text"]
    assert "49.8" in shown["text"]
    assert shown["fidelity"]["ok"]


def test_the_model_sees_chart_bars_and_cannot_name_the_hidden_one(monkeypatch):
    monkeypatch.setenv("LLM_BACKEND", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-key-value")
    seen = {}

    def stub(api_key, model, system, user):
        seen["user"] = user
        return "Place 3 is 13.0 points from the national rate of 20.0 percent. The chart has 15 bars."

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", stub)
    rows = _chart_rows()
    facts = agent_facts(
        1,
        {"n_entities": 15, "n_with_rate": 15, "n_worse": 15, "threshold_pp": 5, "comparator": 0.2},
        sorted(rows, key=lambda row: -row["gap_pp"]),
        {"source_label": "HRSA UDS health centers", "year": 2025},
        open_tasks=0,
    )
    question = "What do the 15 bars show?"
    revealed = agent_turn(1, facts, question, revealed=True, rows=rows)
    assert revealed["backend"] == "groq"
    assert "Place 3" in seen["user"]
    assert "49.8" in seen["user"]
    assert "15" in revealed["text"]
    agent_turn(1, facts, question, revealed=False, rows=rows)
    assert "BRISTOL BAY BOROUGH" in seen["user"]
    assert "49.8" in seen["user"]
    assert "Place 0" in seen["user"]
    assert "A widest bar is hidden" not in seen["user"]


def test_pre_show_hides_a_tied_gap_a_filter_name_and_keeps_a_visible_bar(monkeypatch):
    monkeypatch.setenv("LLM_BACKEND", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-key-value")
    tied = [
        {"entity_name": "Cedar Clinic", "state": "TX", "gap_pp": 12.5, "rate": 0.4},
        {"entity_name": "Maple Clinic", "state": "TX", "gap_pp": 12.5, "rate": 0.4},
        {"entity_name": "Oak Clinic", "state": "TX", "gap_pp": 8.0, "rate": 0.28},
    ]
    facts = agent_facts(
        1,
        {"n_entities": 3, "n_with_rate": 3, "n_worse": 2, "threshold_pp": 5, "comparator": 0.2},
        sorted(tied, key=lambda row: -row["gap_pp"]),
        {"source_label": "HRSA UDS health centers", "year": 2025},
        open_tasks=0,
    )
    quiet = agent_turn(1, facts, "Where is care worse than the national rate?", revealed=False, rows=tied)
    assert "12.5" in quiet["text"]
    assert "Maple Clinic" in quiet["text"]
    assert "Cedar Clinic" in quiet["text"]
    assert "Oak Clinic" in quiet["text"]

    seen = {}

    def stub(api_key, model, system, user):
        seen["user"] = user
        return "Cedar Park Health is 11.0 points from the national rate of 20.0 percent."

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", stub)
    shared = [
        {"entity_name": "Cedar Ridge Clinic", "state": "TX", "gap_pp": 20.0, "rate": 0.45},
        {"entity_name": "Cedar Park Health", "state": "TX", "gap_pp": 11.0, "rate": 0.36},
        {"entity_name": "Oak Clinic", "state": "TX", "gap_pp": 8.0, "rate": 0.33},
    ]
    shared_facts = agent_facts(
        1,
        {"n_entities": 3, "n_with_rate": 3, "n_worse": 2, "threshold_pp": 5, "comparator": 0.2},
        sorted(shared, key=lambda row: -row["gap_pp"]),
        {"source_label": "HRSA UDS health centers", "year": 2025},
        open_tasks=0,
    )
    kept = agent_turn(
        1,
        shared_facts,
        "What is the gap at Cedar Park Health?",
        revealed=False,
        rows=shared,
        search="Cedar Ridge Clinic",
    )
    assert kept["backend"] == "groq"
    assert "Cedar Park Health" in kept["text"]
    assert "Cedar Ridge" in seen["user"]
    assert "name_contains" not in seen["user"]
    asked = agent_turn(
        1,
        shared_facts,
        "Which place has a 11.0 point gap?",
        revealed=False,
        rows=shared,
    )
    assert "Q: Which place has a 11.0 point gap?" in seen["user"]
    assert asked["backend"] == "groq"


def test_a_failed_call_names_the_exception_without_the_key(monkeypatch):
    import httpx

    monkeypatch.setenv("LLM_BACKEND", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-key-value")

    def boom(api_key, model, system, user):
        raise httpx.ReadTimeout("timed out")

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", boom)
    result = agent_turn(1, _facts(), "What should we look at next?")
    assert "TimeoutException" in result["fallback_reason"]
    assert "test-key-value" not in str(result)
    assert "timed out" not in str(result)
    assert "TimeoutException" in agent_caption(result)


def test_no_key_answer_states_the_rate_and_the_visible_span():
    rows = [
        {"entity_name": "Bristol Bay Borough", "state": "AK", "gap_pp": 49.84, "rate": 0.698, "numerator": 698, "denominator": 1000, "entity_id": "A"},
        {"entity_name": "Second Center", "state": "AK", "gap_pp": 49.76, "rate": 0.698, "numerator": 698, "denominator": 1000, "entity_id": "B"},
        {"entity_name": "Oak Clinic", "state": "TX", "gap_pp": 8.0, "rate": 0.28, "numerator": 28, "denominator": 100, "entity_id": "C"},
    ]
    facts = agent_facts(
        1,
        {"n_entities": 3, "n_with_rate": 3, "n_worse": 3, "threshold_pp": 5, "comparator": 0.2},
        sorted(rows, key=lambda row: -row["gap_pp"]),
        {"source_label": "HRSA UDS health centers", "year": 2025},
        open_tasks=0,
    )
    reply = agent_turn(1, facts, "What is the rate for Oak Clinic?", revealed=False, rows=rows, table_rows=rows)
    assert "28.0" in reply["text"]
    assert "Oak Clinic" in reply["text"]
    assert "49.8" in reply["text"]
    assert "Bristol" in reply["text"]
    assert "Those gaps run from" not in reply["text"]
    context = page_context(facts, rows, revealed=False, table_rows=rows, search="Bristol Bay Borough")
    assert context["chart"]["y_axis"] is None
    assert context["filters"]["name_contains"] == ""
    oak = next(row for row in context["table"] if row["name"] == "Oak Clinic")
    assert oak["numerator"] == 28
    assert oak["denominator"] == 100
    assert oak["id"] == "C"


def test_fallback_quotes_the_question_and_places_the_claim():
    rows = []
    for index in range(14):
        gap = 24.6 + index
        rows.append({
            "entity_name": f"Place {index}",
            "state": "TX",
            "gap_pp": gap,
            "rate": 0.4,
        })
    rows.append({
        "entity_name": "BRISTOL BAY BOROUGH",
        "state": "AK",
        "gap_pp": 60.0,
        "rate": 0.8,
    })
    facts = agent_facts(
        1,
        {"n_entities": 15, "n_with_rate": 15, "n_worse": 15, "threshold_pp": 5, "comparator": 0.2},
        sorted(rows, key=lambda row: -float(row["gap_pp"])),
        {"source_label": "HRSA UDS health centers", "year": 2025},
        open_tasks=0,
    )
    question = "about 15 places are off by approximately 25 points from the national average."
    reply = agent_turn(1, facts, question, revealed=False, rows=rows)
    assert "a number" not in reply["text"]
    assert "You asked:" not in reply["text"]
    assert "15 bars" in reply["text"]
    assert "24.6" in reply["text"]
    assert "roughly the low end" in reply["text"]
    assert "BRISTOL" in reply["text"]
    assert "60.0" in reply["text"]
    assert reply["fidelity"]["ok"]


def _official_fifteen():
    rows = []
    for index in range(14):
        rows.append({
            "entity_name": f"Health Center {index}",
            "state": "TX",
            "gap_pp": 24.6 + index,
            "rate": 0.45,
            "numerator": 40 + index,
            "denominator": 100,
            "entity_id": f"ID{index}",
        })
    rows.append({
        "entity_name": "BRISTOL BAY BOROUGH",
        "state": "AK",
        "gap_pp": 49.8,
        "rate": 0.759,
        "numerator": 759,
        "denominator": 1000,
        "entity_id": "BB",
    })
    return rows


def test_the_fifteen_bar_prompt_stays_under_the_token_cap():
    rows = _official_fifteen()
    extra = [
        {"entity_name": f"Table Row {i}", "gap_pp": 1.0, "rate": 0.2, "numerator": i, "denominator": 100}
        for i in range(400)
    ]
    facts = agent_facts(
        1,
        {"n_entities": 958, "n_with_rate": 900, "n_worse": 40, "threshold_pp": 5, "comparator": 0.261},
        sorted(rows, key=lambda row: -row["gap_pp"]),
        {"source_label": "HRSA UDS health centers", "year": 2024},
        open_tasks=0,
    )
    context = page_context(facts, rows, revealed=True, table_rows=rows + extra)
    _system, user, size = build_model_prompt(
        "about 15 places are off by approximately 25 points from the national average.",
        context,
    )
    assert size <= PROMPT_TOKEN_CAP
    assert size == estimate_tokens(_system + user)
    assert "BRISTOL BAY BOROUGH" in user
    assert "Health Center 0" in user
    assert "numerator" not in user
    assert "Table Row" not in user
    assert "49.8" in user
    assert "quote_25.0" in user
    assert "gap_median=" in user
    assert "chart_share_percent=1.6" in user
    assert "within_points=3" in user
    revealed_size = size
    hidden = page_context(facts, rows, revealed=False, table_rows=rows + extra, search="BRISTOL BAY BOROUGH")
    _system, user, size = build_model_prompt("What should we look at next?", hidden)
    assert size <= PROMPT_TOKEN_CAP
    assert "BRISTOL BAY BOROUGH" in user
    assert "49.8" in user
    assert "Health Center 13" in user
    assert "gap_median=" in user
    assert "visible_bars=15" in user
    print(f"revealed_prompt_tokens={revealed_size}")
    print(f"hidden_prompt_tokens={size}")


def test_a_rate_limit_is_busy_and_is_not_retried(monkeypatch):
    import httpx

    monkeypatch.setenv("LLM_BACKEND", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-key-value")
    calls = {"n": 0}

    def post(url, headers=None, json=None, timeout=None):
        calls["n"] += 1
        request = httpx.Request("POST", url)
        response = httpx.Response(413, request=request)
        raise httpx.HTTPStatusError("413", request=request, response=response)

    monkeypatch.setattr("httpx.post", post)
    result = agent_turn(1, _facts(), "What should we look at next?")
    assert calls["n"] == 1
    assert result["fallback_reason"] == "The hosted model was busy (rate limit)."
    assert agent_caption(result) == "The hosted model was busy (rate limit); this answer uses the page figures."
    assert "test-key-value" not in str(result)


def test_mocked_answers_judge_the_claim_and_suggest_a_next_step(monkeypatch):
    monkeypatch.setenv("LLM_BACKEND", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-key-value")
    rows = _official_fifteen()
    facts = agent_facts(
        1,
        {"n_entities": 958, "n_with_rate": 900, "n_worse": 40, "threshold_pp": 5, "comparator": 0.261},
        sorted(rows, key=lambda row: -row["gap_pp"]),
        {"source_label": "HRSA UDS health centers", "year": 2024},
        open_tasks=0,
    )
    claim = "about 15 places are off by approximately 25 points from the national average."

    def judge(api_key, model, system, user):
        assert "at_least=" in user
        assert "within_3=" in user
        assert "gap_median=" in user
        assert "chart_share_percent=" in user
        return (
            "The claim is only partly supported. "
            "The visible gaps run from 24.6 to 37.6 points, so 25 is near the low end, not every bar. "
            "The widest place is still hidden. Look next at the wider bars before opening work."
        )

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", judge)
    judged = agent_turn(1, facts, claim, revealed=False, rows=rows)
    assert judged["backend"] == "groq"
    assert judged["fallback_reason"] is None
    assert "partly supported" in judged["text"]
    assert "You asked:" not in judged["text"]
    assert "BRISTOL" not in judged["text"]
    assert "49.8" not in judged["text"]

    def nxt(api_key, model, system, user):
        return "Look next at the wider visible bars, from 24.6 to 37.6 points. The widest place is still hidden."

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", nxt)
    suggested = agent_turn(1, facts, "What should we look at next?", revealed=False, rows=rows)
    assert suggested["backend"] == "groq"
    assert "Look next" in suggested["text"]
    assert "You asked:" not in suggested["text"]
    assert "Bars I can use" not in suggested["text"]

    def mixed(api_key, model, system, user):
        return "The invented gap is 99 points. Look next at the wider bars, from 24.6 to 37.6 points."

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", mixed)
    trimmed = agent_turn(1, facts, "What should we look at next?", revealed=False, rows=rows)
    assert trimmed["backend"] == "groq"
    assert "99" not in trimmed["text"]
    assert "24.6" in trimmed["text"]
    assert "left out" in agent_caption(trimmed)

    def named(api_key, model, system, user):
        return (
            "BRISTOL BAY BOROUGH is 49.8 points worse. "
            "Look next at the wider bars, from 24.6 to 37.6 points."
        )

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", named)
    gated = agent_turn(1, facts, "What should we look at next?", revealed=False, rows=rows)
    assert gated["backend"] == "groq"
    assert "BRISTOL" in gated["text"]
    assert "49.8" in gated["text"]
    assert "24.6" in gated["text"]

    def spelled(api_key, model, system, user):
        return "A dozen bars sit near 25 points. Look next at the wider bars, from 24.6 to 37.6 points."

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", spelled)
    worded = agent_turn(1, facts, "What should we look at next?", revealed=False, rows=rows)
    assert "dozen" not in worded["text"]
    assert "24.6" in worded["text"]
    assert worded["backend"] == "groq"

    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("LLM_BACKEND", raising=False)
    fallback = agent_turn(1, facts, "What should we look at next?", revealed=False, rows=rows)
    assert fallback["backend"] == "deterministic"
    assert "You asked:" not in fallback["text"]
    assert "Look next at the wider bars" in fallback["text"]
    assert "BRISTOL" not in fallback["text"]


def test_later_weeks_hide_the_count_until_show_me(monkeypatch):
    monkeypatch.setenv("LLM_BACKEND", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-key-value")
    rows = _official_fifteen()
    ranked = sorted(rows, key=lambda row: -row["gap_pp"])
    summary = {"n_entities": 958, "n_with_rate": 900, "n_worse": 40, "threshold_pp": 5, "comparator": 0.261}
    definition = {"source_label": "HRSA UDS health centers", "year": 2024}
    seen = {}

    def grab(api_key, model, system, user):
        seen["user"] = user
        seen["size"] = estimate_tokens(system + user)
        return "The bars are on the page. The place to open is still hidden."

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", grab)
    facts2 = agent_facts(2, summary, ranked, definition, open_tasks=0)
    hidden = agent_turn(2, facts2, "Who is furthest behind?", revealed=False, rows=rows)
    assert hidden["backend"] == "groq"
    assert "BRISTOL" not in hidden["text"]
    assert "49.8" in seen["user"]
    assert seen["size"] <= PROMPT_TOKEN_CAP
    assert reveal_on_insight(2, "BRISTOL BAY BOROUGH is behind", ranked)
    assert not reveal_on_insight(3, "BRISTOL BAY BOROUGH is the one to file", ranked)
    print(f"week2_hidden_prompt_tokens={seen['size']}")

    facts3 = agent_facts(3, summary, ranked, definition, open_tasks=0)

    def zero(api_key, model, system, user):
        seen["w3"] = user
        seen["w3_size"] = estimate_tokens(system + user)
        return "Open 0 tasks now. The spreadsheet is the review list."

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", zero)
    waiting = agent_turn(3, facts3, "Should we open a task?", revealed=False, rows=rows)
    assert "open_tasks" not in seen["w3"]
    assert "0 tasks" not in waiting["text"]
    assert "review list" in waiting["text"]
    assert waiting["backend"] == "groq"
    assert seen["w3_size"] <= PROMPT_TOKEN_CAP
    print(f"week3_hidden_prompt_tokens={seen['w3_size']}")

    def four(api_key, model, system, user):
        return "Resolve closes 4 tasks from this visit. The owner's list stays as it is."

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", four)
    facts4 = agent_facts(5, summary, ranked, definition, open_tasks=4)
    facts4["tableau_linked"] = 0
    closed = agent_turn(5, facts4, "What should we close?", revealed=False, rows=rows)
    assert "4 tasks" not in closed["text"]
    assert "owner's list" in closed["text"].lower() or "owner" in closed["text"].lower()
    assert closed["backend"] == "groq"

    def counted(api_key, model, system, user):
        seen["w4_size"] = estimate_tokens(system + user)
        assert "open_tasks=4" in user
        return "Resolve closes 4 tasks from this visit. The owner's list stays as it is."

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", counted)
    shown = agent_turn(5, facts4, "What should we close?", revealed=True, rows=rows)
    assert shown["backend"] == "groq"
    assert "4 tasks" in shown["text"]
    assert seen["w4_size"] <= PROMPT_TOKEN_CAP
    print(f"week4_shown_prompt_tokens={seen['w4_size']}")


def test_hidden_gap_paraphrases_and_closeout_counts_are_dropped(monkeypatch):
    """A hidden gap number is dropped unless it is the national rate.

    A task or close-out count is dropped in any wording. The same digit used
    as points stays.
    """
    monkeypatch.setenv("LLM_BACKEND", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-key-value")
    rows = _official_fifteen()
    ranked = sorted(rows, key=lambda row: -row["gap_pp"])
    summary = {"n_entities": 958, "n_with_rate": 900, "n_worse": 40, "threshold_pp": 5, "comparator": 0.261}
    definition = {"source_label": "HRSA UDS health centers", "year": 2024}
    facts = agent_facts(1, summary, ranked, definition, open_tasks=0)

    def bare_gap(api_key, model, system, user):
        return "The widest bar is 49.8. Look next at the wider bars."

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", bare_gap)
    echoed = agent_turn(1, facts, "Is the top bar 49.8?", revealed=False, rows=rows)
    assert "49.8" in echoed["text"]
    assert "wider bars" in echoed["text"]

    def national(api_key, model, system, user):
        return "The national rate is 26.1 percent. The widest bar is 49.8."

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", national)
    kept_rate = agent_turn(1, facts, "What is the national rate?", revealed=False, rows=rows)
    assert "26.1" in kept_rate["text"]
    assert "49.8" in kept_rate["text"]

    facts4 = agent_facts(5, summary, ranked, definition, open_tasks=4)

    def open_zero(api_key, model, system, user):
        return "There are 0 still open from this visit. The spreadsheet is the review list."

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", open_zero)
    quiet = agent_turn(3, facts4, "Should we open a task?", revealed=False, rows=rows)
    assert "0 still open" not in quiet["text"]
    assert "review list" in quiet["text"]

    def paraphrase(api_key, model, system, user):
        return "The close-out is 4. It resolves 4. The owner's list stays as it is."

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", paraphrase)
    paraphrased = agent_turn(5, facts4, "Are 4 places worse?", revealed=False, rows=rows)
    assert "close-out is 4" not in paraphrased["text"]
    assert "resolves 4" not in paraphrased["text"]
    assert "owner's list" in paraphrased["text"]

    def mixed_gap(api_key, model, system, user):
        return (
            "Resolve closes 4 tasks from this visit. "
            "A task at 4 points would be outside the visible gaps."
        )

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", mixed_gap)
    mixed = agent_turn(5, facts4, "Are 4 places worse?", revealed=False, rows=rows)
    assert "4 tasks" not in mixed["text"]
    assert "4 points" in mixed["text"]


def test_week_2_prompt_includes_the_visible_gap_and_location_total(monkeypatch):
    """Week 2 shows the week 1 gap, so the model is given that gap and the location total."""
    monkeypatch.setenv("LLM_BACKEND", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-key-value")
    rows = _official_fifteen()
    ranked = sorted(rows, key=lambda row: -row["gap_pp"])
    summary = {"n_entities": 958, "n_with_rate": 900, "n_worse": 40, "threshold_pp": 5, "comparator": 0.261}
    definition = {"source_label": "HRSA UDS health centers", "year": 2024}
    facts = agent_facts(2, summary, ranked, definition, open_tasks=0)
    facts["direction"] = "lower_better"
    seen = {}

    def grab(api_key, model, system, user):
        seen["system"] = system
        seen["user"] = user
        return "958 locations are in this file. BRISTOL BAY BOROUGH is on the chart."

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", grab)
    answer = agent_turn(2, facts, "How many locations are in this week?", revealed=False, rows=rows)
    assert "49.8" in seen["user"]
    assert "BRISTOL BAY BOROUGH" in seen["user"]
    assert "958" in seen["user"]
    assert "cannot show" not in seen["system"].lower()
    assert "958" in answer["text"]
    assert "BRISTOL BAY BOROUGH" in answer["text"]
    assert answer["fallback_reason"] != "A figure that was not on the page was left out."


def test_a_name_or_the_gap_matches_the_insight():
    rows = [{"entity_name": "Cedar Clinic", "gap_pp": 12.5, "rate": 0.4}]
    assert insight_matches("Cedar Clinic is the worst", rows)
    assert insight_matches("I think cedar is behind", rows)
    assert insight_matches("the gap is 12.5 points", rows)
    assert insight_matches("the gap is 12.50 points", rows)
    assert insight_matches("the gap is 2 points", [{"entity_name": "Cedar Clinic", "gap_pp": 2.0}])
    assert insight_matches("County Health Center is the worst", [
        {"entity_name": "County Health Center", "gap_pp": 12.5},
    ])
    assert not insight_matches("", rows)
    assert not insight_matches("   ", rows)
    assert not insight_matches("Where is care worse than the national rate?", rows)
    assert not insight_matches("Where is care worse than the national rate?", [
        {"entity_name": "National Health Center", "gap_pp": 12.5},
    ])
    assert not insight_matches("How many places have a rate?", [
        {"entity_name": "Places Community Clinic", "gap_pp": 12.5},
    ])
    assert not insight_matches("Bravo Clinic is the worst", rows)
    assert not insight_matches("the clinic looks bad", rows)
    assert not insight_matches("the community looks bad", [
        {"entity_name": "Community Health Center of Laredo", "gap_pp": 9.5},
    ])
    assert not insight_matches("Are 2 places worse?", [{"entity_name": "Cedar Clinic", "gap_pp": 2.0}])


def test_draft_uses_only_computed_numbers():
    facts = _facts()
    draft = agent_draft(1, facts)
    result = agent_turn(1, facts)
    assert result["fidelity"]["ok"]
    assert "Cedar Clinic" in draft
    assert "Cedar Clinic" in result["text"]
    assert "not configured" in agent_caption(result)
    assert "written summary" not in agent_caption(result)


def test_missing_key_is_the_written_summary(monkeypatch):
    monkeypatch.setenv("LLM_BACKEND", "groq")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    result = narrate("The national rate is 20.0 percent.", {"national_percent": 20.0})
    assert result["backend"] == "deterministic"
    assert result["fallback_reason"] == "A hosted model is not connected."
    blob = str(result)
    assert "GROQ_API_KEY" not in blob
    assert "Bearer" not in blob


def test_groq_reply_keeps_the_numbers_or_falls_back(monkeypatch):
    monkeypatch.setenv("LLM_BACKEND", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-key-value")

    def ok_complete(api_key, model, system, user):
        assert api_key == "test-key-value"
        assert "test-key-value" not in user
        return user.replace("I looked", "I read")

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", ok_complete)
    kept = narrate("I looked at the file. The national rate is 20.0 percent.", {"national_percent": 20.0})
    assert kept["backend"] == "groq"
    assert "20.0" in kept["text"]
    assert "test-key-value" not in str(kept)

    def bad_complete(api_key, model, system, user):
        return "The national rate is 99 percent."

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", bad_complete)
    rejected = narrate("I looked at the file. The national rate is 20.0 percent.", {"national_percent": 20.0})
    assert rejected["backend"] == "deterministic"
    assert rejected["fallback_reason"] == "The hosted model changed a number."
    assert "99" not in rejected["text"]


def test_paraphrased_denials_drop_on_week_2_and_later(monkeypatch):
    """A hosted model that says the on-page totals are missing loses that sentence."""
    monkeypatch.setenv("LLM_BACKEND", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-key-value")
    rows = [{
        "entity_name": "Cedar Clinic",
        "state": "TX",
        "gap_pp": 12.5,
        "rate": 0.4,
        "numerator": 30,
        "denominator": 50,
    }]
    summary = {"n_entities": 958, "n_with_rate": 900, "n_worse": 4, "threshold_pp": 5, "comparator": 0.261}
    definition = {"source_label": "HRSA UDS health centers", "year": 2024}
    facts = agent_facts(2, summary, rows, definition, open_tasks=0)
    facts["direction"] = "lower_better"
    denied = [
        "The location total is unavailable.",
        "I don't have the total number of locations.",
        "The file does not include a total.",
        "The page does not give the total number of locations.",
        "The counts are not shown, so I cannot say.",
    ]

    def say(text):
        def complete(api_key, model, system, user):
            return text

        return complete

    for sentence in denied:
        monkeypatch.setattr("care_ops_agent.llm._groq_complete", say(sentence))
        answer = agent_turn(2, facts, "How many locations?", revealed=True, rows=rows)
        assert sentence not in answer["text"]
        assert "958" in answer["text"]
        assert "900" in answer["text"]

    week1 = agent_facts(1, summary, rows, definition, open_tasks=0)

    def week1_denial(api_key, model, system, user):
        return "The counts are not shown, so I cannot say."

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", week1_denial)
    kept = agent_turn(1, week1, "How many places have a rate?", revealed=False, rows=rows)
    assert "not shown" in kept["text"]


def test_named_bar_patient_count_must_match_that_bar(monkeypatch):
    """120 patients on Clinic 03 is wrong when that bar has 119, even if another bar has 120."""
    monkeypatch.setenv("LLM_BACKEND", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-key-value")
    rows = [
        {
            "entity_name": "Clinic 03",
            "state": "TX",
            "gap_pp": 20.0,
            "rate": 0.08,
            "numerator": 10,
            "denominator": 129,
        },
        {
            "entity_name": "Clinic 04",
            "state": "MA",
            "gap_pp": 8.0,
            "rate": 0.04,
            "numerator": 5,
            "denominator": 125,
        },
    ]
    summary = {"n_entities": 2, "n_with_rate": 2, "n_worse": 2, "threshold_pp": 5, "comparator": 0.2}
    definition = {"source_label": "HRSA UDS health centers", "year": 2024}
    facts = agent_facts(2, summary, rows, definition, open_tasks=0)
    facts["direction"] = "lower_better"

    def wrong(api_key, model, system, user):
        return "Clinic 03 has 120 patients on."

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", wrong)
    dropped = agent_turn(2, facts, "How many patients?", revealed=True, rows=rows)
    assert "Clinic 03 has 120" not in dropped["text"]
    assert "119" in dropped["text"]

    def right(api_key, model, system, user):
        return "Clinic 03 has 119 patients on."

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", right)
    kept = agent_turn(2, facts, "How many patients?", revealed=True, rows=rows)
    assert "Clinic 03 has 119 patients on." in kept["text"]


def test_bar_name_digits_are_not_treated_as_a_gap_claim():
    rows = [
        {"entity_name": "Clinic 00", "state": "TX", "gap_pp": 12.0, "rate": 0.4, "numerator": 10, "denominator": 40},
        {"entity_name": "Clinic 01", "state": "MA", "gap_pp": 4.0, "rate": 0.3, "numerator": 5, "denominator": 20},
    ]
    facts = agent_facts(
        1,
        {"n_entities": 2, "n_with_rate": 2, "n_worse": 1, "threshold_pp": 5, "comparator": 0.2},
        rows,
        {"source_label": "HRSA UDS health centers", "year": 2025},
        open_tasks=0,
    )
    result = agent_turn(1, facts, "Clinic 00", rows=rows)
    assert "0.0 points" not in result["text"]
    assert "claim of about 0" not in result["text"].lower()


def test_week_2_fallback_gives_totals_counts_and_a_small_denominator_caveat(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    rows = [
        {
            "entity_name": "Bristol Bay",
            "state": "AK",
            "gap_pp": 49.8,
            "rate": 0.69,
            "numerator": 20,
            "denominator": 29,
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
        2,
        {"n_entities": 958, "n_with_rate": 900, "n_worse": 40, "threshold_pp": 5, "comparator": 0.261},
        rows,
        {"source_label": "HRSA UDS health centers", "year": 2024},
        open_tasks=0,
    )
    facts["direction"] = "lower_better"
    answer = agent_turn(2, facts, "Is the widest gap a real gap?", revealed=True, rows=rows)
    text = answer["text"]
    assert "958" in text and "900" in text
    assert "good control (patients)" in text and "poor control (patients)" in text
    assert "only 29 patients" in text
    assert "The chart on the page has" not in text


def test_week_3_and_4_fallbacks_name_connections_and_skip_the_gap_chart(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("ASANA_BACKEND", raising=False)
    monkeypatch.delenv("SALESFORCE_BACKEND", raising=False)
    rows = [{
        "entity_name": "Cedar Clinic",
        "state": "TX",
        "gap_pp": 12.5,
        "rate": 0.4,
        "numerator": 30,
        "denominator": 50,
    }]
    facts = agent_facts(
        3,
        {"n_entities": 2, "n_with_rate": 2, "n_worse": 1, "threshold_pp": 5, "comparator": 0.2},
        rows,
        {"source_label": "HRSA UDS health centers", "year": 2025},
        open_tasks=0,
    )
    facts["direction"] = "lower_better"
    disconnected = agent_turn(3, facts, "What is still not connected?", revealed=False, rows=rows)["text"]
    assert "Asana is not connected." in disconnected
    assert "Salesforce is not connected." in disconnected
    assert "A Tableau Public chart is not linked." in disconnected
    assert "TABLEAU_PUBLIC_URL" not in disconnected
    assert "The chart on the page has" not in disconnected
    assert "horizontal axis" not in disconnected

    monkeypatch.setenv("ASANA_BACKEND", "live")
    monkeypatch.setenv("ASANA_ACCESS_TOKEN", "tok")
    monkeypatch.setenv("ASANA_WORKSPACE_GID", "ws")
    mixed = agent_turn(3, facts, "What is still not connected?", revealed=False, rows=rows)["text"]
    assert "Asana is connected." in mixed
    assert "Salesforce is not connected." in mixed
    assert "A Tableau Public chart is not linked." in mixed

    monkeypatch.setenv("TABLEAU_PUBLIC_URL", "https://public.tableau.com/views/RegionalSampleWorkbook/Storms")
    linked = agent_turn(3, facts, "What is still not connected?", revealed=False, rows=rows)["text"]
    assert "Asana is connected." in linked
    assert "Salesforce is not connected." in linked
    assert "A Tableau Public chart is linked." in linked
    assert "TABLEAU_PUBLIC_URL" not in linked

    facts4 = agent_facts(
        4,
        {"n_entities": 2, "n_with_rate": 2, "n_worse": 1, "threshold_pp": 5, "comparator": 0.2},
        rows,
        {"source_label": "HRSA UDS health centers", "year": 2025},
        open_tasks=1,
    )
    facts4["direction"] = "lower_better"
    owner = agent_turn(4, facts4, "Were the owner's records touched?", revealed=True, rows=rows)["text"]
    assert "were not touched" in owner
    assert "The chart on the page has" not in owner
    remembered = agent_turn(4, facts4, "What should we remember?", revealed=True, rows=rows)["text"]
    assert "owner's original list" in remembered
    assert "0.0 points" not in remembered
    assert "The chart on the page has" not in remembered


def test_groq_error_does_not_repeat_the_key(monkeypatch):
    monkeypatch.setenv("LLM_BACKEND", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-key-value")

    def boom(api_key, model, system, user):
        raise RuntimeError(f"unauthorized {api_key}")

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", boom)
    result = narrate("The national rate is 20.0 percent.", {"national_percent": 20.0})
    assert result["backend"] == "deterministic"
    assert "test-key-value" not in str(result)


def test_prompt_labels_patient_counts_and_location_totals():
    rows = [{
        "entity_name": "Cedar Clinic",
        "state": "TX",
        "gap_pp": 12.5,
        "rate": 0.4,
        "numerator": 30,
        "denominator": 50,
    }]
    facts = agent_facts(
        2,
        {"n_entities": 958, "n_with_rate": 900, "n_worse": 1, "threshold_pp": 5, "comparator": 0.2},
        rows,
        {"source_label": "HRSA UDS health centers", "year": 2025},
        open_tasks=0,
    )
    facts["direction"] = "lower_better"
    context = page_context(facts, rows, revealed=True, table_rows=rows)
    context["week"] = 2
    _system, user, size = build_model_prompt("What should we look at next?", context)
    assert "good_control_patients=20" in user
    assert "poor_control_patients=30" in user
    assert "total_patients=50" in user
    assert "|on=" not in user and "|off=" not in user
    assert "n=958" not in user and "national=958" not in user
    assert "locations_on_page=958" in user
    assert "national_rate_percent=" in user
    assert size <= PROMPT_TOKEN_CAP


def test_list_markers_are_not_treated_as_left_out_figures(monkeypatch):
    from care_ops_agent.ui.agent import PARTIAL_FIGURE

    monkeypatch.setenv("LLM_BACKEND", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-key-value")
    rows = [{"entity_name": "Cedar Clinic", "state": "TX", "gap_pp": 12.5, "rate": 0.4}]
    facts = _facts()
    replies = {"text": ""}

    def complete(api_key, model, system, user):
        return replies["text"]

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", complete)
    replies["text"] = (
        "1. Cedar Clinic is at 40.0 percent. 2. The national rate is 20.0 percent. "
        "Week 2 keeps that comparison."
    )
    listed = agent_turn(1, facts, "What should we look at next?", rows=rows)
    assert "40.0" in listed["text"]
    assert "20.0" in listed["text"]
    assert listed["fallback_reason"] != PARTIAL_FIGURE
    assert "left out" not in agent_caption(listed)

    replies["text"] = "1. Cedar Clinic is at 40.0 percent. The other rate is 99 percent."
    dropped = agent_turn(1, facts, "What should we look at next?", rows=rows)
    assert "99" not in dropped["text"]
    assert "40.0" in dropped["text"]
    assert dropped["fallback_reason"] == PARTIAL_FIGURE

    replies["text"] = "The gap is 99. The next line names Cedar Clinic at 40.0 percent."
    real_figure = agent_turn(1, facts, "What should we look at next?", rows=rows)
    assert "99" not in real_figure["text"]
    assert "40.0" in real_figure["text"]
    assert real_figure["fallback_reason"] == PARTIAL_FIGURE


def test_connection_answer_uses_live_status_when_the_model_is_on(monkeypatch):
    monkeypatch.setenv("LLM_BACKEND", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-key-value")
    monkeypatch.delenv("ASANA_BACKEND", raising=False)
    monkeypatch.delenv("SALESFORCE_BACKEND", raising=False)
    monkeypatch.delenv("TABLEAU_PUBLIC_URL", raising=False)
    monkeypatch.setenv("ASANA_BACKEND", "live")
    monkeypatch.setenv("ASANA_ACCESS_TOKEN", "tok")
    monkeypatch.setenv("ASANA_WORKSPACE_GID", "ws")
    calls = {"n": 0}

    def complete(api_key, model, system, user):
        calls["n"] += 1
        return "Nothing is connected."

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", complete)
    rows = [{"entity_name": "Cedar Clinic", "state": "TX", "gap_pp": 12.5, "rate": 0.4}]
    facts = agent_facts(
        3,
        {"n_entities": 2, "n_with_rate": 2, "n_worse": 1, "threshold_pp": 5, "comparator": 0.2},
        rows,
        {"source_label": "HRSA UDS health centers", "year": 2025},
        open_tasks=0,
    )
    result = agent_turn(3, facts, "What is still not connected?", revealed=True, rows=rows)
    assert calls["n"] == 0
    assert "Asana is connected." in result["text"]
    assert "Salesforce is not connected." in result["text"]
    assert "A Tableau Public chart is not linked." in result["text"]
    assert "Nothing is connected" not in result["text"]
    assert "TABLEAU_PUBLIC_URL" not in result["text"]


def test_week_2_intro_counts_charted_places_and_volume_line_is_grammatical():
    from care_ops_agent.ui.plain import volume_insight
    from care_ops_agent.ui.weeks import WEEKS

    intro = WEEKS[1].intro
    assert "five places" not in intro
    assert "15 places" in intro
    different = volume_insight("Wide Clinic", "Quiet Clinic", 12, "30.0")
    assert "The most patients in poor control are at Quiet Clinic: 12 patients at 30.0 percent." in different
    assert "largest caseload" in different
    assert "most poor control" not in different
    same = volume_insight("Quiet Clinic", "Quiet Clinic", 12, "30.0")
    assert "the most patients in poor control, 12 patients at 30.0 percent." in same
    assert "most poor control" not in same


def test_http_429_retries_with_backoff_then_answers(monkeypatch):
    import httpx

    monkeypatch.setenv("LLM_BACKEND", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-key-value")
    sleeps: list[float] = []
    monkeypatch.setattr("time.sleep", lambda seconds: sleeps.append(seconds))
    calls = {"n": 0}

    def post(url, headers=None, json=None, timeout=None):
        calls["n"] += 1
        request = httpx.Request("POST", url)
        if calls["n"] < 3:
            response = httpx.Response(429, headers={"Retry-After": "2"}, request=request)
            raise httpx.HTTPStatusError("429", request=request, response=response)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Cedar Clinic is at 40.0 percent."}}]},
            request=request,
        )

    monkeypatch.setattr("httpx.post", post)
    rows = [{"entity_name": "Cedar Clinic", "state": "TX", "gap_pp": 12.5, "rate": 0.4}]
    result = agent_turn(1, _facts(), "What should we look at next?", rows=rows)
    assert calls["n"] == 3
    assert sleeps == [2.0, 2.0]
    assert "40.0" in result["text"]
    assert result["fallback_reason"] != "The hosted model was busy (rate limit)."
    assert "test-key-value" not in str(result)


def test_http_429_falls_back_after_three_tries(monkeypatch):
    import httpx

    monkeypatch.setenv("LLM_BACKEND", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-key-value")
    sleeps: list[float] = []
    monkeypatch.setattr("time.sleep", lambda seconds: sleeps.append(seconds))
    calls = {"n": 0}

    def post(url, headers=None, json=None, timeout=None):
        calls["n"] += 1
        request = httpx.Request("POST", url)
        response = httpx.Response(429, request=request)
        raise httpx.HTTPStatusError("429", request=request, response=response)

    monkeypatch.setattr("httpx.post", post)
    result = agent_turn(1, _facts(), "What should we look at next?")
    assert calls["n"] == 3
    assert sleeps == [0.5, 1.0]
    assert result["fallback_reason"] == "The hosted model was busy (rate limit)."
    assert agent_caption(result) == "The hosted model was busy (rate limit); this answer uses the page figures."
    assert "test-key-value" not in str(result)


def _week_two_counted_rows():
    rows = []
    for index in range(14):
        rows.append({
            "entity_name": f"Clinic {index:02d}",
            "state": "TX",
            "gap_pp": 10 + index,
            "rate": 0.4,
            "numerator": 40,
            "denominator": 100,
        })
    rows.append({
        "entity_name": "Cedar Clinic",
        "state": "TX",
        "gap_pp": 49.8,
        "rate": 22 / 29,
        "numerator": 22,
        "denominator": 29,
    })
    return rows


def _week_two_facts(rows):
    facts = agent_facts(
        2,
        {"n_entities": 958, "n_with_rate": 900, "n_worse": 40, "threshold_pp": 5, "comparator": 0.261},
        rows,
        {"source_label": "HRSA UDS health centers", "year": 2024},
        open_tasks=0,
    )
    facts["direction"] = "lower_better"
    return facts


def test_prompt_keys_in_a_reply_become_plain_words(monkeypatch):
    monkeypatch.setenv("LLM_BACKEND", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-key-value")
    rows = [row for row in _week_two_counted_rows() if row["entity_name"] == "Cedar Clinic"]
    facts = _week_two_facts(rows)

    def complete(api_key, model, system, user):
        return (
            "Cedar Clinic has good_control_patients: 7 / poor_control_patients: 22 / total_patients: 29. "
            "locations_on_page: 958 and bars_on_chart=1. national_rate_percent=26.1."
        )

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", complete)
    result = agent_turn(2, facts, "What are the patients behind each percentage?", revealed=True, rows=rows)
    text = result["text"]
    for key in (
        "good_control_patients",
        "poor_control_patients",
        "total_patients",
        "locations_on_page",
        "bars_on_chart",
        "national_rate_percent",
    ):
        assert key not in text
    assert "7 patients in good control, 22 in poor control, 29 total" in text
    assert "958 locations" in text
    assert "a national rate of 26.1 percent" in text
    assert "_" not in text


def test_location_question_keeps_a_share_and_a_total(monkeypatch):
    from care_ops_agent.ui.agent import PARTIAL_FIGURE

    monkeypatch.setenv("LLM_BACKEND", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-key-value")
    rows = _week_two_counted_rows()
    facts = _week_two_facts(rows)
    question = "How many total locations are there, and what are the patients behind each percentage?"
    replies = {"text": ""}

    def complete(api_key, model, system, user):
        return replies["text"]

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", complete)
    replies["text"] = (
        "There are 958 locations on the page. "
        "These 15 bars are 1.56 percent of those locations. "
        "Cedar Clinic has good_control_patients: 7 / poor_control_patients: 22 / total_patients: 29, "
        "about 24.1 percent in good control. "
        "Together the bars have 582 patients in poor control."
    )
    result = agent_turn(2, facts, question, revealed=True, rows=rows)
    assert result["fallback_reason"] != PARTIAL_FIGURE
    assert "left out" not in agent_caption(result)
    assert "958" in result["text"]
    assert "1.56" in result["text"]
    assert "24.1" in result["text"]
    assert "582" in result["text"]
    assert "good_control_patients" not in result["text"]
    assert "7 patients in good control, 22 in poor control, 29 total" in result["text"]

    replies["text"] = "There are 958 locations on the page. The other rate is 99 percent."
    dropped = agent_turn(2, facts, question, revealed=True, rows=rows)
    assert "99" not in dropped["text"]
    assert "958" in dropped["text"]
    assert dropped["fallback_reason"] == PARTIAL_FIGURE


def test_week_2_severity_reply_uses_the_page_context(monkeypatch):
    """Cohen's h, the Wilson bounds, and a comma-grouped patient count are on the page."""
    from care_ops_agent.public.analysis import state_severity
    from care_ops_agent.ui.agent import PARTIAL_FIGURE

    monkeypatch.setenv("LLM_BACKEND", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-key-value")
    rows = [
        {
            "entity_name": "OMNI FAMILY HEALTH",
            "state": "CA",
            "gap_pp": 21.8,
            "rate": 0.478,
            "numerator": 6092,
            "denominator": 12732,
        },
        {
            "entity_name": "PALAU CENTER",
            "state": "PW",
            "gap_pp": 33.8,
            "rate": 0.599,
            "numerator": 582,
            "denominator": 971,
        },
        {
            "entity_name": "GUAM CENTER",
            "state": "GU",
            "gap_pp": 24.9,
            "rate": 0.51,
            "numerator": 393,
            "denominator": 770,
        },
    ]
    summary = {"n_entities": 3, "n_with_rate": 3, "n_worse": 3, "threshold_pp": 5, "comparator": 0.261}
    facts = agent_facts(
        2,
        summary,
        rows,
        {"source_label": "HRSA UDS health centers", "year": 2025},
        open_tasks=0,
    )
    facts["direction"] = "lower_better"
    ranked = state_severity(rows, direction="lower_better", national=summary["comparator"])
    lead = ranked[0]
    large = max(ranked, key=lambda item: item["patients"])
    seen = {}
    replies = {"text": ""}

    def complete(api_key, model, system, user):
        seen["user"] = user
        return replies["text"]

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", complete)
    from care_ops_agent.guards.numeric_fidelity import check_narrative

    checked = {}

    def record(text, facts):
        checked["facts"] = facts
        return check_narrative(text, facts)

    monkeypatch.setattr("care_ops_agent.llm.check_narrative", record)
    question = "Which state has the most severe gap?"
    replies["text"] = (
        f"{lead['state']} is rank {lead['rank']}. "
        f"Its shrunk gap is {lead['shrunk_gap_points']} points and Cohen's h is {lead['effect']}. "
        f"The Wilson interval is {lead['ci_low']} to {lead['ci_high']}. "
        f"{large['state']} has {large['centers']} centers and {large['patients']:,} patients."
    )
    result = agent_turn(2, facts, question, revealed=True, rows=rows)
    assert "state_severity" in seen["user"]
    assert f"rank={lead['rank']}" in seen["user"]
    assert f"shrunk_gap_points={lead['shrunk_gap_points']}" in seen["user"]
    assert f"cohen_h={lead['effect']}" in seen["user"]
    assert f"wilson_low={lead['ci_low']}" in seen["user"]
    assert f"wilson_high={lead['ci_high']}" in seen["user"]
    assert f"centers={lead['centers']}" in seen["user"]
    assert f"patients={lead['patients']}" in seen["user"]
    assert "OMNI FAMILY HEALTH" not in seen["user"]
    assert "21.8" not in seen["user"]
    assert "center_chart" not in seen["user"]
    assert f"rate_percent={lead['rate_percent']}" not in seen["user"]
    state_context = checked["facts"]
    assert state_context["state_only"] is True
    assert state_context["chart"]["bars"] == []
    assert state_context["table"] == []
    context_text = str(state_context)
    assert "OMNI FAMILY HEALTH" not in context_text
    assert "PALAU CENTER" not in context_text
    assert "GUAM CENTER" not in context_text
    assert result["fallback_reason"] != PARTIAL_FIGURE
    assert "left out" not in agent_caption(result)
    assert str(lead["shrunk_gap_points"]) in result["text"]
    assert str(lead["effect"]) in result["text"]
    assert str(lead["ci_low"]) in result["text"]
    assert f"{large['patients']:,}" in result["text"]

    replies["text"] = "OMNI FAMILY HEALTH has the largest gap at 21.8 points."
    agent_turn(2, facts, "Which place has the most patients in poor control?", revealed=True, rows=rows)
    assert "OMNI FAMILY HEALTH" in seen["user"]
    assert "center_chart" in seen["user"]
    assert "state_severity" not in seen["user"]

    replies["text"] = (
        f"{lead['state']} has Cohen's h {lead['effect']}. The other rate is 77.7 percent."
    )
    dropped = agent_turn(2, facts, question, revealed=True, rows=rows)
    assert "77.7" not in dropped["text"]
    assert str(lead["effect"]) in dropped["text"]
    assert dropped["fallback_reason"] == PARTIAL_FIGURE


def test_week_3_selected_state_is_the_only_association_context(monkeypatch):
    """A chosen state is the association block. All US stays the national block."""
    monkeypatch.setenv("LLM_BACKEND", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-key-value")
    rows = []
    for index in range(8):
        gap = 4.0 + index
        rows.append({
            "entity_name": f"Texas {index}",
            "state": "TX",
            "gap_pp": gap,
            "rate": 0.4,
            "numerator": 20,
            "denominator": 50,
            "attributes": {"pct_uninsured": float(gap), "pct_medicaid": 15.0},
        })
        rows.append({
            "entity_name": f"California {index}",
            "state": "CA",
            "gap_pp": gap,
            "rate": 0.4,
            "numerator": 20,
            "denominator": 50,
            "attributes": {"pct_uninsured": 15.0, "pct_medicaid": float(gap)},
        })
    facts = agent_facts(
        3,
        {"n_entities": 16, "n_with_rate": 16, "n_worse": 8, "threshold_pp": 5, "comparator": 0.3},
        rows,
        {"source_label": "HRSA UDS health centers", "year": 2025},
        open_tasks=0,
    )
    facts["direction"] = "lower_better"
    from care_ops_agent.public.analysis import attribute_effects

    lead = attribute_effects(rows, state="CA")[0]
    national_lead = attribute_effects(rows)[0]
    seen = {}

    def complete(api_key, model, system, user):
        seen["user"] = user
        if "scope=CA" in user:
            return (
                f"In CA, {lead['label']} has correlation {lead['correlation']} "
                f"and the strength is {lead['strength']} across {lead['centers']} centers."
            )
        return (
            f"Across the US, {national_lead['label']} has correlation {national_lead['correlation']} "
            f"and the strength is {national_lead['strength']} across {national_lead['centers']} centers."
        )

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", complete)
    result = agent_turn(
        3,
        facts,
        "Which attribute is most associated with the gap?",
        revealed=True,
        rows=rows,
        state="CA",
    )
    assert "scope=CA" in seen["user"]
    assert "Medicaid" in seen["user"]
    assert "strength=strong" in seen["user"]
    assert "scope=US" not in seen["user"]
    assert "scope=TX" not in seen["user"]
    assert "Uninsured" not in seen["user"]
    assert "In CA, Medicaid" in result["text"]
    assert lead["strength"] in result["text"]
    assert str(lead["correlation"]) in result["text"]

    national = agent_turn(
        3,
        facts,
        "Which attribute is most associated with the gap?",
        revealed=True,
        rows=rows,
        state="All US",
    )
    assert "scope=US" in seen["user"]
    assert "scope=CA" not in seen["user"]
    assert national["text"].startswith("Across the US")


def _association_rows():
    rows = []
    for index in range(8):
        gap = 4.0 + index
        rows.append({
            "entity_name": f"Texas {index}",
            "state": "TX",
            "gap_pp": gap,
            "rate": 0.4,
            "numerator": 20,
            "denominator": 50,
            "attributes": {"pct_uninsured": float(gap), "pct_medicaid": 15.0},
        })
        rows.append({
            "entity_name": f"California {index}",
            "state": "CA",
            "gap_pp": gap,
            "rate": 0.4,
            "numerator": 20,
            "denominator": 50,
            "attributes": {"pct_uninsured": 15.0, "pct_medicaid": 30.0 - gap},
        })
    return rows


def test_weeks_3_to_5_typed_answers_match_only_that_weeks_finding(monkeypatch):
    """A close finding unlocks. A question or a wrong claim does not."""
    from care_ops_agent.public.analysis import attribute_effects

    monkeypatch.delenv("TABLEAU_PUBLIC_URL", raising=False)
    rows = _association_rows()
    lead = attribute_effects(rows, state="CA")[0]
    sign = "negative" if lead["correlation"] < 0 else "positive"
    matched = f"{lead['label']} is a {lead['strength']} {sign} association"
    assert reveal_on_insight(3, matched, rows, state="CA")
    assert reveal_on_insight(3, f"{lead['label']} correlation is {lead['correlation']}", rows, state="CA")
    assert not reveal_on_insight(3, f"{lead['label']} is a low positive association", rows, state="CA")
    assert not reveal_on_insight(3, "Rural sites are a strong positive association", rows, state="CA")
    assert not reveal_on_insight(3, "Which attribute is most associated with the gap?", rows, state="CA")
    assert not reveal_on_insight(3, matched, rows, state="TX")
    assert not reveal_on_insight(3, "BRISTOL BAY BOROUGH is the one to file", rows)

    assert reveal_on_insight(4, "A Tableau Public chart is not linked.", rows)
    assert reveal_on_insight(4, "The extract has 16 center rows.", rows)
    assert not reveal_on_insight(4, "A Tableau Public chart is linked.", rows)
    assert not reveal_on_insight(4, "The extract has 3 center rows.", rows)
    assert not reveal_on_insight(4, "Is a Tableau Public chart linked?", rows)

    assert reveal_on_insight(5, "Resolve closes 2 tasks from this visit.", rows, open_tasks=2)
    assert reveal_on_insight(5, "The owner's list stays as it is.", rows, open_tasks=2)
    assert not reveal_on_insight(5, "Resolve closes 9 tasks from this visit.", rows, open_tasks=2)
    assert not reveal_on_insight(5, "What should we close?", rows, open_tasks=2)
    assert not reveal_on_insight(5, "Were the owner's records touched?", rows, open_tasks=2)
