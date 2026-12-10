"""Proof that the design uses APIs that exist in the installed package.

These tests inspect deepagents rather than trusting documentation. They are
the reason the design document can say "verified against deepagents 0.7.44".
"""

from __future__ import annotations

import inspect
import json
from pathlib import Path
from typing import Any

import pytest

deepagents = pytest.importorskip("deepagents")

from deepagents import FilesystemPermission, SubAgent, create_deep_agent  # noqa: E402
from deepagents.backends import FilesystemBackend  # noqa: E402
from langchain_core.language_models.chat_models import BaseChatModel  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402
from langchain_core.outputs import ChatGeneration, ChatResult  # noqa: E402

from submit_warden.models import PriorState, parse_iso  # noqa: E402
from submit_warden.policy import Prefs  # noqa: E402
from submit_warden.session import Session  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"


def test_installed_version_is_pinned():
    from importlib.metadata import version

    assert version("deepagents") == "0.7.44"


def test_filesystem_permission_accepts_documented_arguments():
    permission = FilesystemPermission(operations=["write"], paths=["/**"], mode="deny")
    assert permission.operations == ["write"]
    assert permission.paths == ["/**"]
    assert permission.mode == "deny"


def test_create_deep_agent_exposes_the_arguments_the_design_uses():
    params = inspect.signature(create_deep_agent).parameters
    for name in (
        "model",
        "tools",
        "system_prompt",
        "subagents",
        "permissions",
        "backend",
        "interrupt_on",
        "checkpointer",
        "store",
    ):
        assert name in params, name


def test_subagent_is_a_typed_dict_with_permissions():
    assert SubAgent.__annotations__.get("permissions") is not None
    assert "name" in SubAgent.__annotations__
    assert "description" in SubAgent.__annotations__


def test_filesystem_backend_takes_a_root_directory():
    backend = FilesystemBackend(root_dir=ROOT, virtual_mode=True)
    assert Path(backend.cwd).resolve() == ROOT.resolve()
    assert backend.virtual_mode is True


class _DummyModel(BaseChatModel):
    """Only used to check wiring. It never runs a real completion."""

    @property
    def _llm_type(self) -> str:
        return "dummy"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):  # noqa: ANN001
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="ok"))])

    def bind_tools(self, tools: Any, **kwargs: Any) -> "_DummyModel":
        return self


def test_agent_builds_with_the_three_reads_and_the_approval_gate(tmp_path: Path):
    """The rebuilt wiring: reads, a judgement the agent records, gated writes."""
    import sqlite3

    from submit_warden.agent import build_agent, sqlite_checkpointer
    from submit_warden.core import CoreSession
    from submit_warden.tools import build_tools

    fixture_dir = FIXTURES / "01_deadline_moved"
    meta = json.loads((fixture_dir / "meta.json").read_text(encoding="utf-8"))
    prior = PriorState.from_dict(json.loads((fixture_dir / "prior_state.json").read_text(encoding="utf-8")))
    session = CoreSession.open(prior.contest_id, tmp_path / "state.sqlite", tmp_path,
                               parse_iso(meta["steps"][0]["now"]), Prefs())
    session.seed(prior)

    names = [tool.name for tool in build_tools(session)]
    assert names[:3] == ["read_notice", "read_prior_state", "read_submission_status"]
    assert "read_user_preferences" in names
    assert "decide_state" not in names

    checkpointer = sqlite_checkpointer(tmp_path / "state.sqlite")
    agent = build_agent(session, model=_DummyModel(), checkpointer=checkpointer)
    assert agent is not None
    tables = {row[0] for row in checkpointer.conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    assert {"checkpoints", "writes"} <= tables
    assert {"actions", "contests"} <= tables, "one SQLite file holds both memories"
