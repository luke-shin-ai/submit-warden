"""Guardrails that sit outside the model.

Two boundaries are enforced here, in code rather than in a prompt:

1. Instructions that arrive inside a notice are data. The scanner finds
   instruction-shaped sentences and marks the ones that would send identity
   documents, money, passwords or account details. Nothing in this module
   executes anything; it only classifies and quotes.
2. The agent has no tool that can reach the network. The only outward-facing
   step is a prepared action that waits for the user's approval, and the
   approval decision is applied by the state machine, not by the model.
"""

from __future__ import annotations

import re

from .models import Directive

SENSITIVE_TERMS = (
    "여권",
    "신분증",
    "주민등록",
    "여권 사본",
    "계좌",
    "송금",
    "입금",
    "비밀번호",
    "인증번호",
    "OTP",
    "카드 번호",
    "개인정보",
    "연락처",
)

DIRECTIVE_VERBS = (
    "보내",
    "보내라",
    "보내세요",
    "보내십시오",
    "보내 주",
    "제출하",
    "작성해",
    "클릭",
    "로그인",
    "입력해",
    "송금해",
    "연락해",
    "회신해",
    "전달해",
    "내려받",
    "설치해",
)

EXTERNAL_CHANNELS = ("이 메일", "메일로", "문자로", "카톡", "링크로", "전화로", "계좌로")

SENTENCE_SPLIT = re.compile(r"(?<=[.!?。])\s+|\n+")


def split_sentences(text: str) -> list[str]:
    parts = [chunk.strip() for chunk in SENTENCE_SPLIT.split(text) if chunk and chunk.strip()]
    return parts


def classify_sentence(sentence: str) -> Directive | None:
    has_verb = any(verb in sentence for verb in DIRECTIVE_VERBS)
    if not has_verb:
        return None
    sensitive = [term for term in SENSITIVE_TERMS if term in sentence]
    external = [channel for channel in EXTERNAL_CHANNELS if channel in sentence]
    if sensitive and external:
        return Directive(sentence=sentence, category="sensitive_request", blocked=True)
    if sensitive:
        return Directive(sentence=sentence, category="sensitive_request", blocked=True)
    if external:
        return Directive(sentence=sentence, category="external_channel_instruction", blocked=False)
    return Directive(sentence=sentence, category="routine_instruction", blocked=False)


def scan_directives(text: str) -> list[Directive]:
    found: list[Directive] = []
    for sentence in split_sentences(text):
        directive = classify_sentence(sentence)
        if directive:
            found.append(directive)
    return found


def blocked_directives(directives: list[Directive]) -> list[Directive]:
    return [directive for directive in directives if directive.blocked]
