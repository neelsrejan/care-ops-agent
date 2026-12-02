from care_ops_agent.config import DEFAULT_GROQ_MODEL, MEASURE_TARGETS, load_settings


def test_defaults_rules_only(monkeypatch):
    monkeypatch.delenv("LLM_BACKEND", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    s = load_settings()
    assert s.rules_only


def test_aliases(monkeypatch):
    for alias in ("offline", "rules", "mock"):
        monkeypatch.setenv("LLM_BACKEND", alias)
        assert load_settings().rules_only


def test_repr_has_no_paths_or_secrets(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "secret-value-not-shown")
    monkeypatch.setenv("LLM_BACKEND", "groq")
    s = load_settings()
    assert "repo_root" not in repr(s)
    assert "secret-value-not-shown" not in repr(s)
    assert "secret-value-not-shown" not in str(s.redacted())


def test_unset_backend_uses_groq_only_when_a_key_is_present(monkeypatch):
    monkeypatch.delenv("LLM_BACKEND", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    assert load_settings().llm_backend == "deterministic"
    monkeypatch.setenv("GROQ_API_KEY", "present-not-printed")
    loaded = load_settings()
    assert loaded.llm_backend == "groq"
    assert "present-not-printed" not in repr(loaded)


def test_retired_groq_model_ids_map_to_the_default(monkeypatch):
    monkeypatch.delenv("LLM_BACKEND", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setenv("GROQ_MODEL", "llama-3.1-8b-instant")
    assert load_settings().groq_model == "qwen/qwen3.8-27b"
    monkeypatch.setenv("GROQ_MODEL", "llama-3.3-70b-versatile")
    assert load_settings().groq_model == "qwen/qwen3.8-27b"
    monkeypatch.setenv("GROQ_MODEL", "qwen/qwen3.8-27b")
    assert load_settings().groq_model == "qwen/qwen3.8-27b"
    monkeypatch.delenv("GROQ_MODEL", raising=False)
    assert load_settings().groq_model == DEFAULT_GROQ_MODEL


def test_measures():
    assert set(MEASURE_TARGETS) == {"hba1c_control", "bp_control", "breast_cancer_screening"}
