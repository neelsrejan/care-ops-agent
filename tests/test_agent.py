"""Week 1 agent replies. A missing key stays on the written summary and never leaks."""

from care_ops_agent.llm import narrate
from care_ops_agent.ui.agent import agent_caption, agent_draft, agent_facts, agent_turn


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
    assert "The person asked:" in result["text"]
    assert "99" not in result["text"]
    show = agent_turn(1, facts, "Show me")
    assert "The person asked:" not in show["text"]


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
    assert "The person asked:" not in blocked["text"]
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


def test_draft_uses_only_computed_numbers():
    facts = _facts()
    draft = agent_draft(1, facts)
    result = agent_turn(1, facts)
    assert result["fidelity"]["ok"]
    assert "Cedar Clinic" in draft
    assert "hosted model was not used" in agent_caption(result)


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


def test_groq_error_does_not_repeat_the_key(monkeypatch):
    monkeypatch.setenv("LLM_BACKEND", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-key-value")

    def boom(api_key, model, system, user):
        raise RuntimeError(f"unauthorized {api_key}")

    monkeypatch.setattr("care_ops_agent.llm._groq_complete", boom)
    result = narrate("The national rate is 20.0 percent.", {"national_percent": 20.0})
    assert result["backend"] == "deterministic"
    assert "test-key-value" not in str(result)
