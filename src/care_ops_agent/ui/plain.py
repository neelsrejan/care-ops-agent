"""Gloss that sits beside a term. It does not replace a number or a name."""

from __future__ import annotations

import re

_GLOSS = (
    (re.compile(r"\bcomparator\b", re.I), "the national rate"),
    (re.compile(r"\bPDSA\b"), "plan, do, study, act"),
    (re.compile(r"\bHEDIS-style\b", re.I), "a simplified quality measure, not a certified HEDIS rate"),
)

_HIDDEN = re.compile(r"(://|traceback|/home/|/opt/|/agent/|/var/|/tmp/|\w+Error:)", re.I)


def gloss_text(text: str) -> str:
    """Insert a parenthetical meaning the first time a term appears.

    Digits in the original sentence stay. The gloss is added, not substituted
    for a figure.
    """
    updated = str(text or "")
    for pattern, meaning in _GLOSS:
        if pattern.search(updated) is None:
            continue
        if meaning.casefold() in updated.casefold():
            continue
        updated = pattern.sub(lambda match, meaning=meaning: f"{match.group(0)} ({meaning})", updated, count=1)
    return updated


def safe_prose(text: str) -> str:
    """Drop a sentence that carries a server path or a traceback."""
    kept = []
    for sentence in re.split(r"(?<=[.!?])\s+", str(text or "").strip()):
        if sentence and _HIDDEN.search(sentence) is None:
            kept.append(sentence)
    return " ".join(kept).strip()
