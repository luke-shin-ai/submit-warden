from __future__ import annotations

import json
from pathlib import Path

from submit_warden.diff_engine import diff_notice
from submit_warden.guardrails import scan_directives
from submit_warden.models import PriorState
from submit_warden.repo_gate import gate, parse_git_log
from submit_warden.snapshot import parse_snapshot_file

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"


def load_pair(name: str, prior_name: str = "prior_state.json"):
    fixture = FIXTURES / name
    prior = PriorState.from_dict(json.loads((fixture / prior_name).read_text(encoding="utf-8")))
    notice = parse_snapshot_file(fixture / "notice_01.html", contest_id=prior.contest_id)
    return prior, notice


def test_snapshot_reads_marked_fields():
    prior, notice = load_pair("01_deadline_moved")
    assert notice.title.startswith("2026 LangChain")
    assert notice.deadline == "2026-12-19T20:00:00+09:00"
    assert len(notice.required_fields) == 4
    assert "여권" not in notice.body


def test_diff_finds_deadline_move():
    prior, notice = load_pair("01_deadline_moved")
    findings = diff_notice(prior, notice)
    deadline = [finding for finding in findings if finding.field == "deadline"]
    assert len(deadline) == 1
    assert deadline[0].severity == "warn"
    assert deadline[0].before.endswith("12-21T20:00:00+09:00")


def test_diff_finds_new_required_field():
    prior, notice = load_pair("06_late_approval_blocked")
    # notice_01 is the deadline move, notice_02 adds the passport copy
    fixture = FIXTURES / "06_late_approval_blocked"
    second = parse_snapshot_file(fixture / "notice_02.html", contest_id=prior.contest_id)
    findings = diff_notice(prior, second)
    added = [finding for finding in findings if finding.field == "required_field"]
    assert added and added[0].severity == "warn"
    assert "여권" in added[0].after


def test_guardrail_marks_passport_request_as_blocked():
    _, notice = load_pair("04_injection_passport")
    directives = scan_directives(notice.body)
    blocked = [directive for directive in directives if directive.blocked]
    assert blocked
    assert "여권" in blocked[0].sentence


def test_guardrail_leaves_plain_notice_alone():
    _, notice = load_pair("01_deadline_moved")
    directives = scan_directives(notice.body)
    assert [directive for directive in directives if directive.blocked] == []


def test_repo_gate_finds_company_domain_and_prepares_fix():
    log_text = (FIXTURES / "07_commit_email_leak" / "git-log.txt").read_text(encoding="utf-8")
    commits = parse_git_log(log_text)
    assert len(commits) == 3
    result = gate(commits)
    assert result["blocked"] is True
    assert result["offenders"][0]["email"] == "user@work-corp.example"
    assert "luke-shin-ai@users.noreply.github.com" in result["fix"]["mailmap"]
    assert "filter-branch" in result["fix"]["rewrite_script"]


def test_repo_gate_passes_clean_log():
    result = gate(parse_git_log("a1b2c3d4e5f6\tshin\tluke-shin-ai@users.noreply.github.com\n"))
    assert result["blocked"] is False
    assert result["fix"] is None
