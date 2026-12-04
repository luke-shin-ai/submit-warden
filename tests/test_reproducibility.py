"""The same fixture must decide, hash and record the same way everywhere.

Two clones of this repository sit at different absolute paths, and the demo
is often run twice in the same checkout. Neither should change the trace.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from submit_warden.models import Finding, evidence_sha256
from submit_warden.runner import run_fixture

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"


def test_evidence_hash_ignores_the_checkout_directory():
    findings = [Finding(field="deadline", kind="changed", before="a", after="b")]
    here = evidence_sha256("abc", findings, "/home/me/work/submit-warden/fixtures/01_deadline_moved/notice_01.html")
    elsewhere = evidence_sha256("abc", findings, "/srv/judge/clone/fixtures/01_deadline_moved/notice_01.html")
    assert here == elsewhere


def test_evidence_hash_still_follows_the_file_it_names():
    findings = [Finding(field="deadline", kind="changed", before="a", after="b")]
    first = evidence_sha256("abc", findings, "/srv/judge/clone/fixtures/06/notice_01.html")
    second = evidence_sha256("abc", findings, "/srv/judge/clone/fixtures/06/notice_02.html")
    assert first != second


def test_a_copy_of_the_fixture_produces_the_same_trace(tmp_path: Path):
    copy = tmp_path / "elsewhere" / "fixtures" / "06_late_approval_blocked"
    shutil.copytree(FIXTURES / "06_late_approval_blocked", copy)
    run_fixture(FIXTURES / "06_late_approval_blocked", tmp_path / "a")
    run_fixture(copy, tmp_path / "b")
    assert (tmp_path / "a" / "trace.jsonl").read_bytes() == (tmp_path / "b" / "trace.jsonl").read_bytes()


def test_two_runs_in_one_directory_leave_the_same_trace_and_summary(tmp_path: Path):
    fixture = FIXTURES / "06_late_approval_blocked"
    run_fixture(fixture, tmp_path / "run")
    first_trace = (tmp_path / "run" / "trace.jsonl").read_bytes()
    first_summary = (tmp_path / "run" / "summary.json").read_bytes()
    run_fixture(fixture, tmp_path / "run")
    assert (tmp_path / "run" / "trace.jsonl").read_bytes() == first_trace
    assert (tmp_path / "run" / "summary.json").read_bytes() == first_summary


def test_trace_names_the_source_without_a_local_absolute_path(tmp_path: Path):
    result = run_fixture(FIXTURES / "01_deadline_moved", tmp_path / "01")
    trace = (Path(result.out_dir) / "trace.jsonl").read_text(encoding="utf-8")
    assert str(tmp_path) not in trace
    assert str(ROOT) not in trace
    assert '"path": "notice_01.html"' in trace
