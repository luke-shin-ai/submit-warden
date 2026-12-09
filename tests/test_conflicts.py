"""The contradiction reader: four shapes, no false holds on the other 26.

A false hold is the expensive mistake here. It wakes the user with two quotes
that agree with each other, which is worse than staying quiet. So these tests
pin both directions: every shape fires on its case, and no other case in the
label set fires at all.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from submit_warden.conflicts import detect_conflicts
from submit_warden.extract import crosscheck_deadline
from submit_warden.models import Notice

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "eval" / "cases"

HOLD_CASES = {"KW-06": "limit_value", "CG-04": "field_negation",
              "RL-02": "weight", "RL-03": "eligibility_polarity"}


def load(cid: str) -> Notice:
    return Notice.from_dict(json.loads((CASES / cid / "notice_01.json").read_text(encoding="utf-8")))


def conflicts_for(cid: str) -> list[dict]:
    notice = load(cid)
    consistency = crosscheck_deadline(notice.deadline, notice.body, 2026)
    return detect_conflicts(notice, consistency)


@pytest.mark.parametrize("cid,kind", sorted(HOLD_CASES.items()))
def test_the_shape_fires_on_its_case(cid: str, kind: str):
    kinds = [conflict["kind"] for conflict in conflicts_for(cid)]
    assert kind in kinds, (cid, kinds)


@pytest.mark.parametrize("cid,kind", sorted(HOLD_CASES.items()))
def test_a_conflict_carries_two_quotes(cid: str, kind: str):
    conflict = next(item for item in conflicts_for(cid) if item["kind"] == kind)
    assert conflict["quote_a"] and conflict["quote_b"]
    assert conflict["quote_a"] != conflict["quote_b"]
    assert conflict["reason"]


def test_no_other_case_in_the_label_set_is_read_as_a_contradiction():
    fired = {}
    for path in sorted(CASES.iterdir()):
        cid = path.name
        found = [conflict["kind"] for conflict in conflicts_for(cid)]
        if found:
            fired[cid] = found
    assert set(fired) == set(HOLD_CASES), fired


def test_two_sizes_for_the_same_subject_are_converted_before_comparing():
    notice = Notice.from_dict({
        "contest_id": "x",
        "deadline": "2026-12-13T10:00:00+09:00",
        "required_fields": [],
        "body": "첨부는 ZIP 20GB 이하입니다. 로컬 검사기는 ZIP 20.5GB까지 통과시킵니다.",
    })
    kinds = [conflict["kind"] for conflict in detect_conflicts(notice, {})]
    assert "limit_value" in kinds


def test_two_different_subjects_are_not_a_conflict():
    notice = Notice.from_dict({
        "contest_id": "x",
        "deadline": "2026-12-13T10:00:00+09:00",
        "required_fields": ["영상 3분 이내", "설명서 10쪽 이내"],
        "body": "",
    })
    assert detect_conflicts(notice, {}) == []


def test_a_deadline_read_two_ways_becomes_a_conflict():
    notice = Notice.from_dict({
        "contest_id": "x",
        "deadline": "2026-12-19T20:00:00+09:00",
        "required_fields": [],
        "body": "제출 마감: 2026년 12월 21일 20:00",
    })
    consistency = crosscheck_deadline(notice.deadline, notice.body, 2026)
    conflicts = detect_conflicts(notice, consistency)
    assert [conflict["kind"] for conflict in conflicts] == ["deadline"]
