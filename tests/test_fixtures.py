from __future__ import annotations

import json
from pathlib import Path

import pytest

from submit_warden.policy import Prefs
from submit_warden.runner import run_fixture

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"


def fixture_names() -> list[str]:
    return sorted(path.name for path in FIXTURES.iterdir() if (path / "meta.json").exists())


@pytest.mark.parametrize("name", fixture_names())
def test_fixture_reaches_expected_state(name: str, tmp_path: Path):
    meta = json.loads((FIXTURES / name / "meta.json").read_text(encoding="utf-8"))
    result = run_fixture(FIXTURES / name, tmp_path / name)
    assert result.state == meta["expect_state"], json.loads(
        (tmp_path / name / "summary.json").read_text(encoding="utf-8")
    )["steps"]


def test_correction_withdraws_earlier_approval(tmp_path: Path):
    result = run_fixture(FIXTURES / "05_correction_revert", tmp_path / "05")
    summary = json.loads(Path(result.summary_path).read_text(encoding="utf-8"))
    second = summary["steps"][1]
    assert second["state"] == "PROPOSED"
    assert len(second["withdrawn"]) == 1
    assert second["withdrawn"][0]["status"] == "WITHDRAWN"
    assert second["execution"]["executed"] is False
    assert second["execution"]["status"] == "WITHDRAWN"


def test_already_submitted_contest_stays_silent(tmp_path: Path):
    result = run_fixture(FIXTURES / "09_already_submitted", tmp_path / "09")
    summary = json.loads(Path(result.summary_path).read_text(encoding="utf-8"))
    assert result.state == "SILENT"
    assert "이미 제출을 마쳤고" in " ".join(summary["steps"][0]["reasons"])


def test_eligibility_conflict_holds_with_both_quotes(tmp_path: Path):
    result = run_fixture(FIXTURES / "03_eligibility_affiliate", tmp_path / "03")
    summary = json.loads(Path(result.summary_path).read_text(encoding="utf-8"))
    reasons = " ".join(summary["steps"][0]["reasons"])
    assert result.state == "HELD"
    assert "자격 조항" in reasons


def test_deadline_conflict_holds_and_keeps_both_dates(tmp_path: Path):
    result = run_fixture(FIXTURES / "08_deadline_conflict", tmp_path / "08")
    summary = json.loads(Path(result.summary_path).read_text(encoding="utf-8"))
    step = summary["steps"][0]
    assert result.state == "HELD"
    assert step["reasons"]
    trace = (tmp_path / "08" / "trace.jsonl").read_text(encoding="utf-8")
    assert "2026-12-21" in trace and "2026-12-19" in trace


def test_personalization_window_changes_behaviour(tmp_path: Path):
    """Same notice, one preference changed, different action."""
    fixture = FIXTURES / "01_deadline_moved"
    early = "2026-12-16T09:00:00+09:00"  # 84 hours before the moved deadline
    quiet = run_fixture(fixture, tmp_path / "quiet", prefs=Prefs(notify_window_hours=48), now_override=early,
                        apply_approvals=False)
    loud = run_fixture(fixture, tmp_path / "loud", prefs=Prefs(notify_window_hours=240), now_override=early,
                       apply_approvals=False)
    assert quiet.state == "SILENT"
    assert loud.state == "PROPOSED"
    quiet_summary = json.loads(Path(quiet.summary_path).read_text(encoding="utf-8"))
    assert quiet_summary["steps"][0]["reasons"]


def test_commit_email_gate_blocks_submission(tmp_path: Path):
    result = run_fixture(FIXTURES / "07_commit_email_leak", tmp_path / "07")
    summary = json.loads(Path(result.summary_path).read_text(encoding="utf-8"))
    assert result.submission_blocked is True
    assert summary["steps"][0]["state"] == "PROPOSED"
    actions = summary["steps"][0]["actions"]
    assert any(action["kind"] == "fix_commit_emails" for action in actions)
    assert (tmp_path / "07" / "fix" / "mailmap.txt").exists()
    assert (tmp_path / "07" / "fix" / "rewrite-emails.sh").exists()
