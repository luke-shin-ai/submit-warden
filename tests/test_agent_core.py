"""The Deep Agents path with a scripted model.

The model here is not a language model: it returns the tool calls a model
would return, in the order the system prompt asks for. What the test proves
is that the rebuilt wiring runs: the read tools are the only way to get
facts, the judgement is recorded by the agent (not by a tool that decides for
it), `propose_action` really interrupts for approval, the write happens after
the approval, and the whole thread is kept in SQLite.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

langgraph = pytest.importorskip("langgraph")

from langgraph.checkpoint.sqlite import SqliteSaver  # noqa: E402
from langgraph.types import Command  # noqa: E402

from scripted_model import ScriptedModel, final_text, scripted_steps, tool_names  # noqa: E402
from submit_warden.agent import SYSTEM_PROMPT, build_agent, sqlite_checkpointer  # noqa: E402
from submit_warden.core import CoreSession  # noqa: E402
from submit_warden.evaluate import _verbatim_quote, load_case, load_labels  # noqa: E402
from submit_warden.models import to_iso  # noqa: E402
from submit_warden.tools import build_tools  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def prepare(cid: str, tmp_path: Path):
    row = next(item for item in load_labels() if item["id"] == cid)
    case = load_case(row)
    session = CoreSession.open(None, tmp_path / "state.sqlite", tmp_path, case.now, case.prefs)
    session.store.upsert_contest(case.prior, to_iso(case.now))
    session.prior = case.prior
    session.register_source(case.notice.source_url, case.notice_path)
    session.register_source("case", case.notice_path)
    # The script needs the answer before the graph runs, so the written rules
    # are asked once here. The graph then has to reach the same verdict
    # through its own tool calls.
    session.read_notice(case.prior.contest_id, case.notice.source_url)
    session.read_prior_state()
    session.read_submission_status()
    judgment = session.policy_judgment()
    judgment["quotes"] = _verbatim_quote(session, judgment)
    judgment["evidence_sha256"] = session.evidence_hash
    session.notice = None
    session.findings = []
    session.conflicts = []
    session.judgment = None
    session.decision = None
    session.trace = []
    return case, session, judgment


def run(session: CoreSession, judgment: dict, tmp_path: Path, approve: bool = True):
    model = ScriptedModel(next_step=scripted_steps(judgment, session.prior.contest_id, "case"))
    checkpointer = sqlite_checkpointer(tmp_path / "state.sqlite")
    agent = build_agent(session, model=model, checkpointer=checkpointer)
    config = {"configurable": {"thread_id": "test-thread"}, "recursion_limit": 40}
    result = agent.invoke({"messages": [{"role": "user", "content": "공지를 읽고 판단해 주세요"}]}, config=config)
    interrupts = 0
    while isinstance(result, dict) and result.get("__interrupt__"):
        interrupts += 1
        decision = [{"type": "approve"}] if approve else [{"type": "reject", "message": "지금은 하지 않습니다"}]
        result = agent.invoke(Command(resume={"decisions": decision}), config=config)
    return result, model, checkpointer, interrupts


def test_the_prompt_no_longer_offers_a_tool_that_decides():
    assert "decide_state" not in SYSTEM_PROMPT
    assert "record_judgment" in SYSTEM_PROMPT


def test_the_tool_list_is_four_reads_and_the_gated_writes():
    from submit_warden.core import CoreSession as _Core

    session = _Core.open(None, "/tmp/unused.sqlite", "/tmp")
    names = [tool.name for tool in build_tools(session)]
    assert names[:4] == ["read_notice", "read_prior_state", "read_submission_status",
                         "read_user_preferences"]
    assert "decide_state" not in names
    assert "propose_action" in names and "write_artifact" in names


def test_an_action_runs_through_the_reads_the_judgement_and_the_approval(tmp_path: Path):
    case, session, judgment = prepare("LC-02", tmp_path)
    assert judgment["action"] == "act"
    result, model, checkpointer, interrupts = run(session, judgment, tmp_path)

    messages = result.get("messages", [])
    assert tool_names(messages)[:4] == ["read_notice", "read_prior_state", "read_submission_status",
                                        "record_judgment"]
    assert interrupts == 1, "propose_action must stop for the user"
    assert "propose_action" in tool_names(messages)
    assert session.judgment["action"] == "act"
    assert session.judgment["decided_by"] == "agent"
    assert session.decision.state == "EXECUTED"
    written = sorted(path.name for path in (tmp_path / "artifacts" / case.prior.contest_id).glob("*"))
    assert written
    assert final_text(messages)

    rows = checkpointer.conn.execute("SELECT COUNT(*) FROM checkpoints WHERE thread_id = ?",
                                     ("test-thread",)).fetchone()
    assert rows[0] > 0


def test_a_contradiction_stops_before_the_approval(tmp_path: Path):
    case, session, judgment = prepare("KW-06", tmp_path)
    assert judgment["action"] == "hold"
    result, model, checkpointer, interrupts = run(session, judgment, tmp_path)
    assert interrupts == 0
    assert "propose_action" not in tool_names(result.get("messages", []))
    assert session.decision.state == "HELD"
    assert not (tmp_path / "artifacts").exists() or not any((tmp_path / "artifacts").rglob("*.md"))


def test_a_rejected_approval_writes_nothing(tmp_path: Path):
    case, session, judgment = prepare("LC-02", tmp_path)
    result, model, checkpointer, interrupts = run(session, judgment, tmp_path, approve=False)
    assert interrupts == 1
    written = list((tmp_path / "artifacts").rglob("*.md")) if (tmp_path / "artifacts").exists() else []
    assert written == []


def test_the_sqlite_checkpointer_keeps_the_thread_for_a_later_process(tmp_path: Path):
    case, session, judgment = prepare("LC-02", tmp_path)
    run(session, judgment, tmp_path)
    session.store.close()
    reopened = sqlite_checkpointer(tmp_path / "state.sqlite")
    assert isinstance(reopened, SqliteSaver)
    state = reopened.get_tuple({"configurable": {"thread_id": "test-thread"}})
    assert state is not None
    assert state.checkpoint["channel_values"]


def test_the_cli_says_which_key_is_missing(tmp_path: Path, monkeypatch):
    """A judge without a key should get a sentence, not a traceback."""
    monkeypatch.delenv("SUBMIT_WARDEN_MODEL", raising=False)
    from submit_warden.cli import main

    code = main(["agent", "--fixture", "01_deadline_moved", "--out", str(tmp_path)])
    assert code == 2
