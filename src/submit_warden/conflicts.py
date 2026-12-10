"""Contradictions the notice carries inside itself.

The boundary document puts one case outside the agent's authority: when two
official sources state different values for the same field, the agent stops
and shows both instead of picking one. `crosscheck_deadline` already does
that for the deadline. This module extends the same idea to three other
shapes that real contest pages produce:

    limit_value      two size or count limits for the same subject
                     (web rules say ZIP 20GB, the local kit checks 32GiB)
    weight           one line scores by explicit weights, another says the
                     items are weighted equally
    field_negation   one required field says another required field cannot
                     be handed in at the same time

Every rule here is a reading of the text, not of the intent behind it. It
reports what it saw, with the two quotes, and the agent decides whether that
is a contradiction worth stopping for. A rule that fires wrongly costs a
false hold, so each one is written narrow and the label set is the check.
"""

from __future__ import annotations

import re
from typing import Any

from .models import Notice

NEGATION_WORDS = ("불가", "할 수 없", "안 됩", "금지", "cannot", "may not", "not be able")
EQUAL_WEIGHT_WORDS = ("동일 가중", "동일한 가중", "같은 가중", "weighted equally", "equally weighted", "균등")
WEIGHT_NUMBER = re.compile(r"\d{1,3}\s*(?:%|점|points?)")
BARE_NUMBER = re.compile(r"(?<![\d.])\d{1,3}(?![\d.])")
RESTRICTIVE_WORDS = ("불가", "참가할 수 없", "제외", "제한", "자격 없음", "부적격", "only",
                     "not be accepted", "will not", "may not")
PERMISSIVE_WORDS = ("환영", "가능", "누구나", "자격 있음", "welcome", "can be", "both new")

LIMIT = re.compile(r"(\d+(?:\.\d+)?)\s*(GiB|GB|MiB|MB|KiB|KB|TB|쪽|분|시간|개|자)")
UNIT_DIMENSION = {
    "GiB": "bytes", "GB": "bytes", "MiB": "bytes", "MB": "bytes", "KiB": "bytes", "KB": "bytes", "TB": "bytes",
    "쪽": "count", "개": "count",
    "분": "time", "시간": "time",
    "자": "chars",
}
UNIT_FACTOR = {
    "GiB": 1024 ** 3, "GB": 10 ** 9, "MiB": 1024 ** 2, "MB": 10 ** 6, "KiB": 1024, "KB": 1000, "TB": 10 ** 12,
    "쪽": 1.0, "개": 1.0, "분": 60.0, "시간": 3600.0, "자": 1.0,
}

# Korean particles that turn a noun into a phrase. Stripped only from the end
# of a token, and only when something is left.
PARTICLES = ("으로는", "에서는", "으로", "에서", "까지", "부터", "보다", "이나", "라도",
             "의", "은", "는", "이", "가", "을", "를", "로", "와", "과", "도", "만", "에", "께")

TOKEN_SPLIT = re.compile(r"[\s,;:()\[\]{}<>\"'`·/|~!?]+")
GENERIC_TOKENS = {"제출", "제출물", "공개", "필수", "포함", "이내", "이하", "안내", "확인", "관련", "그리고", "또는"}


def _strip_particles(token: str) -> str:
    for particle in PARTICLES:
        if token.endswith(particle) and len(token) - len(particle) >= 2:
            return token[: -len(particle)]
    return token


def _subject_before(text: str, start: int) -> str:
    """The noun a limit belongs to, taken from the text just before it."""
    head = text[:start]
    tokens = [token for token in TOKEN_SPLIT.split(head) if token]
    if not tokens:
        return ""
    token = _strip_particles(tokens[-1])
    if not token or token.replace(".", "").isdigit():
        return ""
    if len(token) < 2:
        return ""
    return token.lower()


def _sentence_around(text: str, start: int, end: int) -> str:
    left = max(text.rfind("\n", 0, start), text.rfind(". ", 0, start), text.rfind("다. ", 0, start))
    stop = min([index for index in (text.find("\n", end), text.find(". ", end)) if index != -1] or [len(text)])
    return text[left + 1: stop + 1].strip()


def limit_conflicts(notice: Notice) -> list[dict[str, Any]]:
    """Two different limits stated for the same subject inside one notice."""
    text = "\n".join(part for part in (notice.title, " ".join(notice.required_fields), notice.body) if part)
    statements: list[dict[str, Any]] = []
    for match in LIMIT.finditer(text):
        unit = match.group(2)
        value = float(match.group(1)) * UNIT_FACTOR[unit]
        statements.append({
            "subject": _subject_before(text, match.start()),
            "dimension": UNIT_DIMENSION[unit],
            "value": value,
            "quote": _sentence_around(text, match.start(), match.end()),
            "raw": match.group(0),
        })

    conflicts: list[dict[str, Any]] = []
    by_key: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for statement in statements:
        if not statement["subject"]:
            continue
        by_key.setdefault((statement["dimension"], statement["subject"]), []).append(statement)
    for (dimension, subject), group in by_key.items():
        values = {round(statement["value"], 3) for statement in group}
        if len(values) < 2:
            continue
        largest = max(values)
        smallest = min(values)
        if smallest and (largest - smallest) / smallest <= 0.01:
            continue
        first = group[0]
        second = next(s for s in group[1:] if round(s["value"], 3) != round(first["value"], 3))
        conflicts.append({
            "kind": "limit_value",
            "field": "required_field",
            "subject": subject,
            "dimension": dimension,
            "quote_a": first["quote"],
            "quote_b": second["quote"],
            "reason": "같은 대상(%s)의 %s 상한이 %s와 %s로 두 번 적혀 있습니다."
                      % (_display(subject), _dimension_label(dimension), first["raw"], second["raw"]),
        })
    return conflicts


def _display(subject: str) -> str:
    """Uppercase a latin subject, leave a Korean one alone."""
    return subject.upper() if subject.isascii() else subject


def _dimension_label(dimension: str) -> str:
    return {"bytes": "용량", "count": "개수", "time": "시간", "chars": "글자 수"}.get(dimension, dimension)


def weight_conflicts(notice: Notice) -> list[dict[str, Any]]:
    """One line scores by explicit weights, another says equal weights."""
    lines = [line.strip() for line in notice.judging_criteria if line.strip()]
    equal = [line for line in lines if any(word in line for word in EQUAL_WEIGHT_WORDS)]
    weighted = [line for line in lines
                if WEIGHT_NUMBER.search(line) or len(BARE_NUMBER.findall(line)) >= 2]
    if not equal or not weighted:
        return []
    return [{
        "kind": "weight",
        "field": "judging_criteria",
        "quote_a": equal[0],
        "quote_b": weighted[0],
        "reason": "한 줄은 항목을 동일 가중으로 채점한다고 하고, 다른 줄은 항목마다 다른 배점을 적고 있습니다.",
    }]


def eligibility_polarity_conflicts(notice: Notice) -> list[dict[str, Any]]:
    """One eligibility line rules a kind of project out, another welcomes it."""
    lines = [line.strip() for line in notice.eligibility if line.strip()]
    restrictive = [line for line in lines if any(word in line for word in RESTRICTIVE_WORDS)]
    permissive = [line for line in lines if any(word in line for word in PERMISSIVE_WORDS)]
    if not restrictive or not permissive or restrictive[0] == permissive[0]:
        return []
    return [{
        "kind": "eligibility_polarity",
        "field": "eligibility",
        "quote_a": restrictive[0],
        "quote_b": permissive[0],
        "reason": "같은 자격 항목을 한 줄은 받아들인다고 하고 다른 줄은 받지 않는다고 적고 있습니다.",
    }]


def _tokens(text: str) -> set[str]:
    tokens: set[str] = set()
    for raw in TOKEN_SPLIT.split(text):
        token = _strip_particles(raw.strip())
        if len(token) < 2 or token in GENERIC_TOKENS:
            continue
        tokens.add(token.lower())
    return tokens


def field_negation_conflicts(notice: Notice) -> list[dict[str, Any]]:
    """A required field that says another required field cannot be handed in."""
    fields = [field for field in notice.required_fields if field.strip()]
    conflicts: list[dict[str, Any]] = []
    for line in fields:
        if not any(word in line for word in NEGATION_WORDS):
            continue
        line_tokens = _tokens(line)
        for other in fields:
            if other is line:
                continue
            shared = {token for token in _tokens(other) if token in line_tokens and len(token) >= 2}
            if not shared:
                continue
            conflicts.append({
                "kind": "field_negation",
                "field": "required_field",
                "quote_a": other,
                "quote_b": line,
                "reason": "두 필수 항목이 한 제출물에서 서로를 막습니다. %s / %s. 같은 제출물로 둘을 함께 채울 수 있는지 원문만으로는 정해지지 않습니다."
                          % (other, line),
            })
            break
    return conflicts


def detect_conflicts(notice: Notice, consistency: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Every contradiction found in this one notice, in a fixed order."""
    conflicts: list[dict[str, Any]] = []
    consistency = consistency or {}
    if consistency.get("conflict"):
        conflicts.append({
            "kind": "deadline",
            "field": "deadline",
            "quote_a": "구조화 필드: %s" % consistency.get("structured"),
            "quote_b": "본문 문장: %s" % consistency.get("from_text"),
            "reason": "같은 공지 안에서 마감 날짜가 두 가지로 읽힙니다.",
        })
    conflicts.extend(limit_conflicts(notice))
    conflicts.extend(weight_conflicts(notice))
    conflicts.extend(eligibility_polarity_conflicts(notice))
    conflicts.extend(field_negation_conflicts(notice))
    return conflicts
