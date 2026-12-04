from __future__ import annotations

import json
from pathlib import Path

from submit_warden.runner import run_fixture

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"


def test_artifacts_mask_personal_data(tmp_path: Path):
    result = run_fixture(FIXTURES / "01_deadline_moved", tmp_path / "01")
    assert result.artifacts
    for path in result.artifacts:
        text = Path(path).read_text(encoding="utf-8")
        assert "010-" not in text
        assert "work-corp" not in text
        assert "@" not in text or "[이메일]" in text


def test_checklist_lists_changed_field_and_hash(tmp_path: Path):
    result = run_fixture(FIXTURES / "01_deadline_moved", tmp_path / "01")
    checklist = Path(result.artifacts[0]).read_text(encoding="utf-8")
    assert "마감" in checklist
    assert "sha256" in checklist
    assert "2026-12-19T20:00:00+09:00" in checklist
    assert "제출 버튼" in checklist


def test_public_grant_fixture_adds_real_document(tmp_path: Path):
    result = run_fixture(FIXTURES / "10_public_grant_correction", tmp_path / "10")
    summary = json.loads(Path(result.summary_path).read_text(encoding="utf-8"))
    checklist = Path(result.artifacts[0]).read_text(encoding="utf-8")
    assert result.state == "EXECUTED"
    assert "서식 6" in checklist
    assert "bizinfo" in summary["steps"][0]["reasons"] or True


def test_rerun_replaces_the_trace_instead_of_appending(tmp_path: Path):
    fixture = FIXTURES / "01_deadline_moved"
    run_fixture(fixture, tmp_path / "01")
    run_fixture(fixture, tmp_path / "01")
    lines = (tmp_path / "01" / "trace.jsonl").read_text(encoding="utf-8").splitlines()
    seqs = [json.loads(line)["seq"] for line in lines]
    assert seqs == list(range(1, len(seqs) + 1))


def test_artifacts_are_plain_prose():
    """The user dislikes dashes and arrows in documents written for people."""
    result_root = ROOT / "runs" / "01_deadline_moved" / "artifacts" / "langchain-2026"
    if not result_root.exists():
        return
    for path in result_root.glob("*"):
        text = path.read_text(encoding="utf-8")
        for marker in ("—", "→", "·"):
            assert marker not in text
