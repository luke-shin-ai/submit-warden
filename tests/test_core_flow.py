"""The [core] loop: three read tools, the judgement gate, the invalidation.

The point of these tests is the boundary, not the happy path. A model may say
anything; what stops it is code:

    the gate refuses an action over a contradiction, over a restriction, or
    over a quote that is not in the notice
    an approval is bound to the hash of the evidence it was given for, and is
    withdrawn when that evidence moves, even across a process restart
    an artifact cannot be written without a judgement that has evidence
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from submit_warden.core import CoreSession
from submit_warden.models import (
    APPROVED,
    PROPOSED,
    REJECTED,
    WITHDRAWN,
    Notice,
    PriorState,
    new_action_id,
    parse_iso,
    to_iso,
)
from submit_warden.policy import Prefs

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "eval" / "cases"
NOW = parse_iso("2026-12-17T20:00:00+09:00")


def write_case(folder: Path, prior: dict, notice: dict) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "prior_state.json").write_text(json.dumps(prior, ensure_ascii=False), encoding="utf-8")
    (folder / "notice_01.json").write_text(json.dumps(notice, ensure_ascii=False), encoding="utf-8")
    return folder / "notice_01.json"


def langchain_prior(**overrides) -> dict:
    base = {
        "contest_id": "langchain-2026",
        "name": "2026 LangChain Personal Agent Hackathon",
        "deadline": "2026-12-18T20:00:00+09:00",
        "eligibility": ["개인 또는 팀 참가 가능"],
        "required_fields": ["10쪽 설명서", "3분 이내 영상"],
        "judging_criteria": [],
        "submission_status": "draft",
        "body": "제출 마감은 2026-12-18 20:00입니다.",
    }
    base.update(overrides)
    return base


def langchain_notice(**overrides) -> dict:
    base = {
        "contest_id": "langchain-2026",
        "title": "제출 마감 2일 앞당김 안내",
        "deadline": "2026-12-17T20:00:00+09:00",
        "eligibility": ["개인 또는 팀 참가 가능"],
        "required_fields": ["10쪽 설명서", "3분 이내 영상"],
        "judging_criteria": [],
        "body": "제출 마감을 2026-12-17 20:00으로 앞당깁니다.",
        "source_url": "https://aifactory.space/ko/competitions/9326",
        "retrieved_at": "2026-12-17T15:00:00+09:00",
        "source_id": "notice_01",
    }
    base.update(overrides)
    return base


def open_session(tmp_path: Path, prior_dict: dict, now=NOW, prefs: Prefs | None = None) -> CoreSession:
    session = CoreSession.open(None, tmp_path / "state.sqlite", tmp_path, now, prefs or Prefs())
    session.store.upsert_contest(PriorState.from_dict(prior_dict), to_iso(now))
    session.prior = PriorState.from_dict(prior_dict)
    return session


# ------------------------------------------------------------------ read tools
def test_the_three_read_tools_answer_what_the_prompt_asks_for(tmp_path: Path):
    notice_path = write_case(tmp_path / "case", langchain_prior(), langchain_notice())
    session = open_session(tmp_path, langchain_prior())
    session.register_source("case", notice_path)

    notice = session.read_notice("langchain-2026", "case")
    assert notice["sha256"] and notice["deadline"] == "2026-12-17T20:00:00+09:00"
    assert notice["body"].startswith("제출 마감을")
    assert "deadline_readings" in notice and "conflicts" in notice

    prior = session.read_prior_state("langchain-2026")
    changed = [item["field"] for item in prior["differences"] if item["field"] not in ("title", "body")]
    assert changed == ["deadline"]
    assert prior["evidence_sha256"]

    status = session.read_submission_status("langchain-2026")
    assert status["submitted"] is False and status["tab_open"] is True


def test_the_judgement_gate_refuses_an_action_over_a_contradiction(tmp_path: Path):
    """KW-06: two size limits. Acting on it would pick one behind the user's back."""
    prior = json.loads((CASES / "KW-06" / "prior_state.json").read_text(encoding="utf-8"))
    path = CASES / "KW-06" / "notice_01.json"
    session = open_session(tmp_path, prior)
    session.register_source("kw", path)
    session.read_notice(prior["contest_id"], "kw")
    assert session.conflicts

    refused = session.record_judgment("act", "필수 항목이 바뀌어 점검표를 다시 만듭니다.")
    assert refused["accepted"] is False
    assert any("충돌" in problem for problem in refused["problems"])
    assert session.judgment is None


def test_the_judgement_gate_refuses_a_quote_the_notice_does_not_contain(tmp_path: Path):
    notice_path = write_case(tmp_path / "case", langchain_prior(), langchain_notice())
    session = open_session(tmp_path, langchain_prior())
    session.register_source("case", notice_path)
    session.read_notice("langchain-2026", "case")
    refused = session.record_judgment("act", "마감이 앞당겨졌습니다.", quotes="마감이 3일 미뤄졌습니다.")
    assert refused["accepted"] is False
    assert any("인용" in problem for problem in refused["problems"])


def test_the_judgement_gate_refuses_an_action_when_nothing_changed(tmp_path: Path):
    prior = langchain_prior()
    notice = langchain_notice(deadline=prior["deadline"], body=prior["body"], title=prior["name"])
    notice_path = write_case(tmp_path / "case", prior, notice)
    session = open_session(tmp_path, prior)
    session.register_source("case", notice_path)
    session.read_notice("langchain-2026", "case")
    refused = session.record_judgment("act", "새 요건이 생겼습니다.")
    assert refused["accepted"] is False


def test_a_deferred_change_keeps_its_recheck_time(tmp_path: Path):
    prior = langchain_prior(deadline="2026-12-18T20:00:00+09:00")
    notice = langchain_notice(deadline="2026-12-30T20:00:00+09:00", body="마감을 2026-12-30 20:00으로 연장합니다.")
    notice_path = write_case(tmp_path / "case", prior, notice)
    session = open_session(tmp_path, prior, prefs=Prefs(notify_window_hours=48))
    session.register_source("case", notice_path)
    session.read_notice("langchain-2026", "case")
    judgment = session.policy_judgment()
    assert judgment["action"] == "defer"
    assert judgment["recheck_at"].startswith("2026-12-28")
    assert session.record_judgment(judgment["action"], judgment["reason"],
                                   recheck_at=judgment["recheck_at"])["accepted"] is True
    assert session.apply_judgment()["state"] == "SILENT"


# ------------------------------------------------------------------ approvals
def test_an_approval_raised_in_one_process_is_withdrawn_in_the_next(tmp_path: Path):
    """The whole point of the SQLite checkpointer and the SQLite action rows.

    Process 1 reads a moved deadline, proposes a checklist and stops, waiting
    for the user. The user never answers. Process 2 opens the same state file,
    reads a second correction, and the waiting approval loses its ground.
    """
    first_notice = write_case(tmp_path / "case", langchain_prior(), langchain_notice())

    session = open_session(tmp_path, langchain_prior())
    session.register_source("case", first_notice)
    session.read_notice("langchain-2026", "case")
    judgment = session.policy_judgment()
    assert session.record_judgment(judgment["action"], judgment["reason"])["accepted"] is True
    session.apply_judgment()
    # Staged, not run: this is the row a crash between request and write
    # would leave behind, and the row the user has not answered yet.
    staged = session.stage_action("prepare_submission", "바뀐 마감으로 점검표를 다시 만듭니다.")
    action_id = staged["action_id"]
    assert session.store.get_action(action_id)["status"] == PROPOSED
    bound = session.store.get_action(action_id)["evidence_sha256"]
    assert bound == session.evidence_hash
    session.store.close()

    later = write_case(tmp_path / "case2", langchain_prior(),
                       langchain_notice(deadline="2026-12-16T20:00:00+09:00",
                                        body="제출 마감을 2026-12-16 20:00으로 다시 앞당깁니다."))
    session4 = CoreSession.open("langchain-2026", tmp_path / "state.sqlite", tmp_path,
                                parse_iso("2026-12-17T18:00:00+09:00"), Prefs())
    assert [item["action_id"] for item in session4.store.open_actions("langchain-2026")] == [action_id]
    session4.register_source("case2", later)
    session4.read_notice("langchain-2026", "case2")
    judgment = session4.policy_judgment()
    assert judgment["action"] == "invalidate"
    assert session4.record_judgment(judgment["action"], judgment["reason"])["accepted"] is True
    decision = session4.apply_judgment()
    assert decision["state"] == WITHDRAWN
    assert [item["action_id"] for item in decision["actions_withdrawn"]] == [action_id]

    stored = session4.store.get_action(action_id)
    assert stored["status"] == WITHDRAWN
    events = [event["event"] for event in session4.store.events("langchain-2026")]
    assert "approval_invalidated" in events
    invalidation = next(event for event in session4.store.events("langchain-2026")
                        if event["event"] == "approval_invalidated")
    assert invalidation["payload"]["bound_evidence_sha256"] == bound
    assert invalidation["payload"]["current_evidence_sha256"] != bound


def test_an_approved_action_cannot_run_after_the_notice_moves(tmp_path: Path):
    notice_path = write_case(tmp_path / "case", langchain_prior(), langchain_notice())
    session = open_session(tmp_path, langchain_prior())
    session.register_source("case", notice_path)
    session.read_notice("langchain-2026", "case")
    judgment = session.policy_judgment()
    session.record_judgment(judgment["action"], judgment["reason"])
    session.apply_judgment()
    proposal = session.propose_action("prepare_submission", "점검표", session.evidence_hash)
    bound = proposal["action"]["evidence_sha256"]
    session.store.update_action_status(proposal["action"]["action_id"], APPROVED, "승인", to_iso(NOW))

    # The page moves again before the executor runs.
    moved = write_case(tmp_path / "case2", langchain_prior(),
                       langchain_notice(deadline="2026-12-16T20:00:00+09:00",
                                        body="제출 마감을 2026-12-16 20:00으로 다시 앞당깁니다."))
    session.register_source("case2", moved)
    session.now = parse_iso("2026-12-17T18:30:00+09:00")
    session.read_notice("langchain-2026", "case2")

    execution = session.approve_and_execute(proposal["action"]["action_id"])
    assert execution["executed"] is False
    assert execution["status"] == WITHDRAWN
    assert execution["bound_evidence_sha256"] == bound
    assert execution["current_evidence_sha256"] != bound


def test_the_artifact_gate_refuses_without_evidence(tmp_path: Path):
    notice_path = write_case(tmp_path / "case", langchain_prior(), langchain_notice())
    session = open_session(tmp_path, langchain_prior())
    session.register_source("case", notice_path)
    session.read_notice("langchain-2026", "case")
    with pytest.raises(ValueError):
        session.write_artifacts()  # no judgement at all
    judgment = session.policy_judgment()
    session.record_judgment(judgment["action"], judgment["reason"])
    session.apply_judgment()
    session.judgment["evidence"] = []  # an agent that cites nothing
    with pytest.raises(PermissionError):
        session.write_artifacts()


def test_a_rejected_request_stays_rejected(tmp_path: Path):
    prior = json.loads((CASES / "KW-07" / "prior_state.json").read_text(encoding="utf-8"))
    session = open_session(tmp_path, prior)
    raw = prior["open_actions"][0]
    from submit_warden.models import ActionRequest

    seeded = ActionRequest(
        action_id=raw["action_id"], contest_id=prior["contest_id"], kind=raw["kind"],
        status=PROPOSED, fields=raw["fields"], summary="이전 요청", evidence=[], created_at=to_iso(NOW),
        evidence_sha256=raw.get("evidence_sha256", ""),
    )
    session.store.save_action(seeded, to_iso(NOW))
    session.store.update_action_status(seeded.action_id, REJECTED, "추가 제출은 하지 않습니다.", to_iso(NOW))
    stored = session.store.get_action(seeded.action_id)
    assert stored["status"] == REJECTED
    assert session.store.open_actions(prior["contest_id"]) == []
