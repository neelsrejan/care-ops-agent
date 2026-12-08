"""Tests do not inherit a hosted-model key from the environment."""

import pytest


@pytest.fixture(autouse=True)
def _no_hosted_model_key(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
