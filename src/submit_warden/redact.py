"""Masking personal data before it reaches an artifact.

Artifacts are handed to the user and, in the demo, shown on screen. A
notice can contain a phone number, an email address or a real name, so the
renderer runs every artifact through this module first.
"""

from __future__ import annotations

import re

PHONE_RE = re.compile(r"\b0\d{1,2}[- ]?\d{3,4}[- ]?\d{4}\b")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")

DEFAULT_TERMS = ("work-corp", "Luke Shin", "Luke Shin")


def redact(text: str, extra_terms: list[str] | None = None) -> str:
    masked = PHONE_RE.sub("[전화번호]", text)
    masked = EMAIL_RE.sub("[이메일]", masked)
    for term in tuple(DEFAULT_TERMS) + tuple(extra_terms or []):
        if term and term in masked:
            masked = masked.replace(term, "[가림]")
    return masked
