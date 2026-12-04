"""Reading a deadline out of the visible text, and comparing readings.

The structured field is what the page carries in its markup. The sentences
are what a person reads. The reader subagent is what an LLM reads. When the
three do not agree, the agent holds instead of guessing. A hidden or quietly
changed date is a classic trick in a fake notice, and it is also the exact
place where an LLM adds value over a regular expression, so both readings
are kept and compared.
"""

from __future__ import annotations

import re

FULL_DATE = re.compile(r"(20\d{2})\s*[.\-/년]\s*(\d{1,2})\s*[.\-/월]\s*(\d{1,2})")
MONTH_DAY = re.compile(r"(?<!\d)(\d{1,2})\s*월\s*(\d{1,2})\s*일")
DEADLINE_WORDS = ("마감", "제출 기한", "제출기한", "마감일", "마감 시각")


def _normalize(year: int, month: int, day: int) -> str:
    return "%04d-%02d-%02d" % (year, month, day)


def deadline_sentences(body: str) -> list[str]:
    found: list[str] = []
    for line in body.splitlines():
        if any(word in line for word in DEADLINE_WORDS):
            found.append(line.strip())
    if not found:
        for sentence in re.split(r"(?<=[.!?。])\s+", body):
            if any(word in sentence for word in DEADLINE_WORDS):
                found.append(sentence.strip())
    return [line for line in found if line]


def extract_from_text(body: str, reference_year: int) -> list[str]:
    """Dates in sentences that talk about the deadline.

    A date that opens a range is not the deadline. Real 기업마당 pages carry
    "2026.1.1.~ 공고마감일까지" inside 사업개요, which names the start of the
    support period; reading it as the deadline made a live page look like it
    disagreed with itself. A date followed by ~, ∼ or 부터 starts a range, so
    it is skipped and only a closing date counts.
    """
    dates: list[str] = []
    for line in deadline_sentences(body):
        for pattern in (FULL_DATE, MONTH_DAY):
            for match in pattern.finditer(line):
                rest = line[match.end():].lstrip().lstrip(".·,、")
                if rest.startswith(("~", "∼", "부터")):
                    continue
                if pattern is FULL_DATE:
                    dates.append(_normalize(int(match.group(1)), int(match.group(2)), int(match.group(3))))
                else:
                    dates.append(_normalize(reference_year, int(match.group(1)), int(match.group(2))))
    deduped: list[str] = []
    for date in dates:
        if date not in deduped:
            deduped.append(date)
    return deduped


def crosscheck_deadline(
    structured_iso: str,
    body: str,
    reference_year: int,
    reader_iso: str | None = None,
) -> dict:
    """Compare the markup value, the visible text and the reader extraction."""
    candidates = extract_from_text(body, reference_year)
    structured_date = structured_iso[:10]
    text_date = candidates[0] if candidates else None
    reader_date = reader_iso[:10] if reader_iso else None

    sources = {
        "structured": structured_date,
        "from_text": text_date,
        "reader": reader_date,
        "candidates": candidates,
    }
    readings = [value for value in (structured_date, text_date, reader_date) if value]
    conflict = len(set(readings)) > 1
    if conflict:
        summary = "기계가 읽은 값과 본문에서 읽은 값이 다릅니다"
        if reader_date and reader_date != structured_date and reader_date == text_date:
            summary = "LLM이 읽은 값과 본문이 일치하고, 마크업 값만 다릅니다"
    else:
        summary = "세 갈래 읽기가 같은 날짜를 가리킵니다"
    return {**sources, "conflict": conflict, "summary": summary}
