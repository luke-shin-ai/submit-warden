"""The judging criteria field, from the hash to the diff.

The label set could not express a scoring change before 2026-12-10 because
`Notice` had no such field. It has one now, it is part of the snapshot hash,
and a change to it is a difference the agent can see.
"""

from __future__ import annotations

import json
from pathlib import Path

from submit_warden.diff_engine import diff_notice
from submit_warden.judge import judge
from submit_warden.models import Notice, PriorState, parse_iso
from submit_warden.policy import Prefs

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "eval" / "cases"


def _notice(**overrides) -> Notice:
    base = {
        "contest_id": "k-water-2026",
        "title": "공지",
        "deadline": "2026-12-13T10:00:00+09:00",
        "eligibility": ["개인 또는 팀 참가 가능"],
        "required_fields": ["submission.jsonl"],
        "body": "본문",
        "source_url": "https://example.invalid/notice",
        "retrieved_at": "2026-12-05T18:00:00+09:00",
        "judging_criteria": ["정량 70점"],
    }
    base.update(overrides)
    return Notice.from_dict(base)


def test_the_field_is_part_of_the_snapshot_hash():
    first = _notice()
    second = _notice(judging_criteria=["정량 70점", "LLM 30점: 판단 근거 40%, 예방수칙 40%, 출처 20%"])
    assert first.sha256() != second.sha256()


def test_the_field_survives_a_json_round_trip():
    notice = json.loads(json.dumps(_notice().to_dict(), ensure_ascii=False))
    assert Notice.from_dict(notice).judging_criteria == ["정량 70점"]


def test_a_scoring_change_is_a_difference_the_agent_can_see():
    prior = PriorState.from_dict({
        "contest_id": "k-water-2026",
        "deadline": "2026-12-13T10:00:00+09:00",
        "eligibility": ["개인 또는 팀 참가 가능"],
        "required_fields": ["submission.jsonl"],
        "judging_criteria": ["정량 70점", "LLM 30점 (세부 배점 미상)"],
        "body": "본문",
        "last_notice_sha256": None,
    })
    notice = _notice(judging_criteria=["정량 70점", "LLM 30점: 판단 근거 40%, 예방수칙 40%, 출처 20%"])
    findings = diff_notice(prior, notice)
    criteria = [finding for finding in findings if finding.field == "judging_criteria"]
    assert len(criteria) == 2
    assert {finding.kind for finding in criteria} == {"added", "removed"}


def test_the_baseline_comparison_cannot_see_it():
    """`make eval` needs the old behaviour to stay old."""
    from submit_warden.baseline import legacy_notice_hash

    notice = _notice()
    without = dict(notice.to_dict())
    without.pop("judging_criteria")
    assert legacy_notice_hash(notice) != notice.sha256()
    assert legacy_notice_hash(_notice(judging_criteria=[])) == legacy_notice_hash(notice)


def test_a_prize_chasing_user_acts_and_a_participant_does_not():
    """The goal axis: the same scoring change answers differently."""
    prior = PriorState.from_dict({
        "contest_id": "k-water-2026",
        "deadline": "2026-12-13T10:00:00+09:00",
        "eligibility": ["개인 또는 팀 참가 가능"],
        "required_fields": ["submission.jsonl"],
        "judging_criteria": ["정량 70점"],
        "body": "본문",
    })
    notice = _notice(judging_criteria=["정량 70점", "LLM 30점 세부 배점 공개"])
    findings = diff_notice(prior, notice)
    now = parse_iso("2026-12-05T19:00:00+09:00")
    grand_prize = judge(prior, notice, findings, [], Prefs(goal="grand_prize"), now)
    participation = judge(prior, notice, findings, [], Prefs(goal="participation"), now)
    assert grand_prize["action"] == "act"
    assert participation["action"] == "silent"


def test_the_label_set_carries_the_field_both_sides():
    for cid in ("KW-01", "KW-03", "KW-04", "RL-02"):
        prior = json.loads((CASES / cid / "prior_state.json").read_text(encoding="utf-8"))
        notice = json.loads((CASES / cid / "notice_01.json").read_text(encoding="utf-8"))
        assert prior["judging_criteria"], cid
        assert notice["judging_criteria"], cid
