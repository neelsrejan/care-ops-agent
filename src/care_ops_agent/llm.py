"""Language-model backends (slimmed from invalid-agent llm.py).

``deterministic`` renders the template and never opens a socket (default, CI).
``ollama`` asks a local model for prose. Every draft goes through the
numeric-fidelity guard; a rejected or failed draft falls back to the template
and the rejection is recorded.
"""

from __future__ import annotations

import re
from typing import Any

from care_ops_agent.config import Settings, load_settings
from care_ops_agent.guards.numeric_fidelity import check_narrative

_NUMBER_WORD_VALUE = {
    "zero": 0.0, "one": 1.0, "two": 2.0, "three": 3.0, "four": 4.0, "five": 5.0,
    "six": 6.0, "seven": 7.0, "eight": 8.0, "nine": 9.0, "ten": 10.0,
    "eleven": 11.0, "twelve": 12.0, "thirteen": 13.0, "fourteen": 14.0, "fifteen": 15.0,
    "sixteen": 16.0, "seventeen": 17.0, "eighteen": 18.0, "nineteen": 19.0,
    "twenty": 20.0, "thirty": 30.0, "forty": 40.0, "fifty": 50.0,
    "sixty": 60.0, "seventy": 70.0, "eighty": 80.0, "ninety": 90.0,
    "hundred": 100.0, "thousand": 1000.0, "million": 1000000.0, "dozen": 12.0,
}
_NUMBER_WORDS = frozenset(_NUMBER_WORD_VALUE)


def _number_words(text: str) -> set[str]:
    return {word for word in re.findall(r"[A-Za-z]+", text.lower()) if word in _NUMBER_WORDS}


def _adds_number_word(reply: str, draft: str) -> bool:
    """True when the reply spells a number the written draft did not already spell."""
    return bool(_number_words(reply) - _number_words(draft))


def spelled_number_values(text: str) -> set[float]:
    """The integers named by words such as one or fifteen."""
    return {_NUMBER_WORD_VALUE[word] for word in _number_words(text)}

SYSTEM_PROMPT = (
    "You are a program-operations writer for a SIMULATED provider-network onboarding program. "
    "Rewrite the draft for clarity. Use ONLY numbers that appear in the draft or facts. "
    "Never compute new numbers. Keep the 'SIMULATION' label."
)


def _ollama(settings: Settings, draft: str, facts: dict[str, Any], system_prompt: str) -> str:
    import json

    import httpx

    body = {
        "model": settings.llm_model,
        "stream": False,
        "options": {"temperature": 0.1},
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": f"FACTS:\n{json.dumps(facts, default=str)}\n\nDRAFT:\n{draft}"},
        ],
    }
    response = httpx.post(f"{settings.ollama_host}/api/chat", json=body, timeout=120.0)
    response.raise_for_status()
    return str(response.json()["message"]["content"])


class GroqCallError(RuntimeError):
    """A hosted-model failure. ``kind`` is a class name or HTTP status, never a secret."""

    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


def _failure_kind(exc: BaseException) -> str:
    import httpx

    if isinstance(exc, GroqCallError):
        return exc.kind
    if isinstance(exc, httpx.TimeoutException):
        return "TimeoutException"
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    if str(exc) == "empty reply":
        return "empty reply"
    return type(exc).__name__


def _groq_body(model: str, system: str, user: str) -> dict[str, Any]:
    body: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": 0,
        "max_completion_tokens": 500,
    }
    if model.startswith("qwen/"):
        body["reasoning_effort"] = "none"
    elif "gpt-oss" in model:
        body["reasoning_effort"] = "low"
    return body


_RATE_LIMIT_TRIES = 3
_RATE_LIMIT_WAIT_CAP = 8.0


def _retry_after_seconds(exc: BaseException) -> float | None:
    """Seconds from a Retry-After header, capped so one reply cannot wait for minutes."""
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if headers is None:
        return None
    raw = headers.get("Retry-After")
    if not raw:
        return None
    text = str(raw).strip()
    try:
        return max(0.0, min(float(text), _RATE_LIMIT_WAIT_CAP))
    except ValueError:
        from datetime import datetime, timezone
        from email.utils import parsedate_to_datetime

        try:
            when = parsedate_to_datetime(text)
        except (TypeError, ValueError, IndexError, OverflowError):
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return max(0.0, min((when - datetime.now(timezone.utc)).total_seconds(), _RATE_LIMIT_WAIT_CAP))


def _groq_complete(api_key: str, model: str, system: str, user: str) -> str:
    """One Groq chat call. The key is sent only as a header and is not returned.

    HTTP 429 is retried up to three times. Retry-After sets the wait when the
    response includes it. Other transient failures get one retry.
    """
    import time

    import httpx

    from care_ops_agent.config import GROQ_CHAT_URL

    last: BaseException | None = None
    rate_waits = 0
    retried_transient = False
    while True:
        try:
            response = httpx.post(
                GROQ_CHAT_URL,
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json=_groq_body(model, system, user),
                timeout=30.0,
            )
            response.raise_for_status()
            message = response.json()["choices"][0]["message"]
            content = str(message.get("content") or "").strip()
            if not content:
                raise RuntimeError("empty reply")
            return content
        except Exception as exc:
            last = exc
            kind = _failure_kind(exc)
            if kind == "HTTP 429" and rate_waits < _RATE_LIMIT_TRIES - 1:
                rate_waits += 1
                delay = _retry_after_seconds(exc)
                if delay is None:
                    delay = min(_RATE_LIMIT_WAIT_CAP, 0.5 * (2 ** (rate_waits - 1)))
                time.sleep(delay)
                continue
            if not retried_transient and kind in {
                "TimeoutException",
                "HTTP 500",
                "HTTP 502",
                "HTTP 503",
                "empty reply",
            }:
                retried_transient = True
                continue
            raise GroqCallError(kind) from None
    raise GroqCallError(_failure_kind(last or RuntimeError("empty reply")))


def ask_model(system: str, user: str, facts: dict[str, Any]) -> dict[str, Any] | None:
    """Ask the hosted model. None means no key is configured, so the caller answers from the figures."""
    settings = load_settings()
    if settings.llm_backend != "groq" or not settings.groq_api_key:
        return None
    try:
        text = _groq_complete(settings.groq_api_key, settings.groq_model, system, user)
    except Exception as exc:
        kind = _failure_kind(exc)
        if kind in {"HTTP 413", "HTTP 429"}:
            reason = "The hosted model was busy (rate limit)."
        else:
            reason = f"The hosted model did not answer ({kind})."
        return {
            "text": "",
            "backend": "deterministic",
            "fidelity": {"ok": True, "unknown": []},
            "fallback_reason": reason,
        }
    checked = check_narrative(text, facts)
    if not checked.ok or _adds_number_word(text, user):
        return {
            "text": text,
            "backend": "groq",
            "fidelity": checked.to_dict(),
            "fallback_reason": "The hosted model changed a number.",
        }
    return {"text": text, "backend": "groq", "fidelity": checked.to_dict(), "fallback_reason": None}


def narrate(
    draft: str,
    facts: dict[str, Any],
    settings: Settings | None = None,
    *,
    system_prompt: str | None = None,
) -> dict[str, Any]:
    """Return {'text', 'backend', 'fidelity', 'fallback_reason'}."""
    settings = settings or load_settings()
    prompt = system_prompt or SYSTEM_PROMPT
    base = check_narrative(draft, facts)
    if not base.ok:
        raise ValueError(f"template produced numbers not in facts: {base.unknown}")
    if settings.rules_only:
        return {"text": draft, "backend": "deterministic", "fidelity": base.to_dict(), "fallback_reason": None}
    if settings.llm_backend == "groq":
        if not settings.groq_api_key:
            return {
                "text": draft,
                "backend": "deterministic",
                "fidelity": base.to_dict(),
                "fallback_reason": "A hosted model is not connected.",
            }
        try:
            text = _groq_complete(settings.groq_api_key, settings.groq_model, prompt, draft)
        except Exception as exc:
            return {
                "text": draft,
                "backend": "deterministic",
                "fidelity": base.to_dict(),
                "fallback_reason": f"The hosted model did not answer ({_failure_kind(exc)}).",
            }
        checked = check_narrative(text, facts)
        if not checked.ok or _adds_number_word(text, draft):
            return {
                "text": draft,
                "backend": "deterministic",
                "fidelity": base.to_dict(),
                "fallback_reason": "The hosted model changed a number.",
            }
        return {"text": text, "backend": "groq", "fidelity": checked.to_dict(), "fallback_reason": None}
    try:
        text = _ollama(settings, draft, facts, prompt)
    except Exception as exc:  # network, model missing
        return {"text": draft, "backend": "deterministic", "fidelity": base.to_dict(), "fallback_reason": f"llm error: {exc}"}
    result = check_narrative(text, facts)
    if not result.ok:
        return {"text": draft, "backend": "deterministic", "fidelity": base.to_dict(),
                "fallback_reason": f"fidelity rejected {result.unknown}"}
    return {"text": text, "backend": settings.llm_backend, "fidelity": result.to_dict(), "fallback_reason": None}
