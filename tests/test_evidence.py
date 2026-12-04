from __future__ import annotations

import json
from pathlib import Path

from submit_warden.models import EXECUTED, PROPOSED, WITHDRAWN, PriorState, parse_iso
from submit_warden.policy import Prefs
from submit_warden.runner import run_fixture
from submit_warden.session import Session

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"


def make_session(tmp_path: Path, fixture: str) -> tuple[Session, Path]:
    fixture_dir = FIXTURES / fixture
    meta = json.loads((fixture_dir / "meta.json").read_text(encoding="utf-8"))
    prior = PriorState.from_dict(json.loads((fixture_dir / "prior_state.json").read_text(encoding="utf-8")))
    now = parse_iso((meta["steps"][0].get("now") or meta["now"]))
    session = Session.open(prior.contest_id, tmp_path / "state.sqlite", tmp_path, now, Prefs())
    session.seed(prior)
    return session, fixture_dir


def test_evidence_binding_blocks_a_late_approval(tmp_path: Path):
    session, fixture_dir = make_session(tmp_path, "06_late_approval_blocked")
    first = fixture_dir / "notice_01.html"
    session.load(str(first))
    decision = session.decide()
    action = decision["actions_created"][0]
    assert action["status"] == PROPOSED
    bound = action["evidence_sha256"]
    assert bound

    # New evidence arrives before the user answers.
    session.advance()
    session.now = parse_iso("2026-12-19T09:00:00+09:00")
    session.load(str(fixture_dir / "notice_02.html"))
    session.decide()

    execution = session.approve_and_execute(action["action_id"])
    assert execution["executed"] is False
    assert execution["status"] == WITHDRAWN
    assert execution["bound_evidence_sha256"] == bound
    assert execution["current_evidence_sha256"] != bound
    stored = session.store.get_action(action["action_id"])
    assert stored["status"] == WITHDRAWN
    events = [event["event"] for event in session.store.events()]
    assert "execution_blocked" in events


def test_approval_with_same_evidence_executes_and_writes(tmp_path: Path):
    session, fixture_dir = make_session(tmp_path, "01_deadline_moved")
    session.load(str(fixture_dir / "notice_01.html"))
    decision = session.decide()
    action = decision["actions_created"][0]
    execution = session.approve_and_execute(action["action_id"])
    assert execution["executed"] is True
    assert execution["status"] == EXECUTED
    artifacts = list((tmp_path / "artifacts" / "langchain-2026").glob("*"))
    assert len(artifacts) == 3
    stored = session.store.get_action(action["action_id"])
    assert stored["status"] == EXECUTED


def test_withdrawn_action_cannot_execute_later(tmp_path: Path):
    session, fixture_dir = make_session(tmp_path, "05_correction_revert")
    session.load(str(fixture_dir / "notice_01.html"))
    action = session.decide()["actions_created"][0]
    session.advance()
    session.now = parse_iso("2026-12-19T09:00:00+09:00")
    session.load(str(fixture_dir / "notice_02.html"))
    session.decide()
    stored = session.store.get_action(action["action_id"])
    assert stored["status"] == WITHDRAWN
    execution = session.approve_and_execute(action["action_id"])
    assert execution["executed"] is False


def test_gated_tool_rechecks_hash_before_writing(tmp_path: Path):
    """The single approval step in the agent path also blocks on stale evidence."""
    session, fixture_dir = make_session(tmp_path, "01_deadline_moved")
    session.load(str(fixture_dir / "notice_01.html"))
    session.decide()
    approved = session.evidence_hash

    session.load(str(FIXTURES / "06_late_approval_blocked" / "notice_02.html"))
    session.decide()
    outcome = session.propose_and_execute("prepare_submission", "승인 카드", approved)
    assert outcome["execution"]["executed"] is False
    assert outcome["execution"]["status"] == WITHDRAWN
    assert not (tmp_path / "artifacts").exists() or not any((tmp_path / "artifacts").rglob("*.md"))


def test_replay_is_reproducible(tmp_path: Path):
    first = run_fixture(FIXTURES / "01_deadline_moved", tmp_path / "a")
    second = run_fixture(FIXTURES / "01_deadline_moved", tmp_path / "b")
    assert first.state == second.state == "EXECUTED"
    paths_a = sorted(Path(path).name for path in first.artifacts)
    paths_b = sorted(Path(path).name for path in second.artifacts)
    assert paths_a == paths_b
    for name in paths_a:
        content_a = (tmp_path / "a" / "artifacts" / "langchain-2026" / name).read_text(encoding="utf-8")
        content_b = (tmp_path / "b" / "artifacts" / "langchain-2026" / name).read_text(encoding="utf-8")
        assert content_a == content_b
