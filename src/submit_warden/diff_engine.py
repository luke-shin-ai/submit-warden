"""Deterministic comparison layer.

This module is the part that the model is not allowed to do. Deadlines,
eligibility lines, required fields and snapshot hashes are compared with
plain Python, so the same two snapshots produce the same findings on any
machine, with or without an LLM.
"""

from __future__ import annotations

from .models import Finding, Notice, PriorState, hours_between, parse_iso

RESTRICTION_WORDS = ("참가 불가", "참가할 수 없", "제외", "제한", "자격 없음", "부적격")
RELAXATION_WORDS = ("제한 없음", "누구나", "참가 가능", "자격 있음")


def _eligibility_severity(line: str, kind: str) -> str:
    if kind == "added" and any(word in line for word in RESTRICTION_WORDS):
        return "blocker"
    if kind == "removed" and any(word in line for word in RESTRICTION_WORDS):
        return "info"
    return "warn"


def diff_notice(prior: PriorState, notice: Notice, include_judging: bool = True) -> list[Finding]:
    """Field by field difference between two snapshots.

    `include_judging=False` reproduces the pre-contest comparison, which had
    no judging criteria field at all. Only the baseline in `make eval` calls
    it that way.
    """
    findings: list[Finding] = []

    if prior.deadline != notice.deadline:
        before_dt = parse_iso(prior.deadline)
        after_dt = parse_iso(notice.deadline)
        moved_hours = hours_between(after_dt, before_dt)
        severity = "warn" if moved_hours < 0 else "info"
        findings.append(
            Finding(
                field="deadline",
                kind="changed",
                before=prior.deadline,
                after=notice.deadline,
                severity=severity,
                quote=f"{notice.deadline} (이전 {prior.deadline}, {moved_hours:+.1f}시간)",
            )
        )

    before_lines = set(prior.eligibility)
    after_lines = set(notice.eligibility)
    for line in sorted(after_lines - before_lines):
        kind = "added"
        findings.append(
            Finding(
                field="eligibility",
                kind=kind,
                before=None,
                after=line,
                severity=_eligibility_severity(line, kind),
                quote=line,
            )
        )
    for line in sorted(before_lines - after_lines):
        kind = "removed"
        findings.append(
            Finding(
                field="eligibility",
                kind=kind,
                before=line,
                after=None,
                severity=_eligibility_severity(line, kind),
                quote=line,
            )
        )

    before_fields = set(prior.required_fields)
    after_fields = set(notice.required_fields)
    for name in sorted(after_fields - before_fields):
        findings.append(
            Finding(
                field="required_field",
                kind="added",
                before=None,
                after=name,
                severity="warn",
                quote=name,
            )
        )
    for name in sorted(before_fields - after_fields):
        findings.append(
            Finding(
                field="required_field",
                kind="removed",
                before=name,
                after=None,
                severity="info",
                quote=name,
            )
        )

    if include_judging:
        before_criteria = set(prior.judging_criteria)
        after_criteria = set(notice.judging_criteria)
        for line in sorted(after_criteria - before_criteria):
            findings.append(
                Finding(
                    field="judging_criteria",
                    kind="added",
                    before=None,
                    after=line,
                    severity="warn",
                    quote=line,
                )
            )
        for line in sorted(before_criteria - after_criteria):
            findings.append(
                Finding(
                    field="judging_criteria",
                    kind="removed",
                    before=line,
                    after=None,
                    severity="warn",
                    quote=line,
                )
            )

    if prior.body.strip() and prior.body.strip() != notice.body.strip():
        findings.append(
            Finding(
                field="body",
                kind="changed",
                before=prior.body.strip()[:400],
                after=notice.body.strip()[:400],
                severity="info",
                quote="본문 문장이 바뀌었습니다. 판단은 아래 문장 단위 검사로 합니다.",
            )
        )

    if prior.name and notice.title and prior.name.strip() != notice.title.strip():
        findings.append(
            Finding(
                field="title",
                kind="changed",
                before=prior.name,
                after=notice.title,
                severity="info",
                quote=notice.title,
            )
        )

    return findings


def summarize(findings: list[Finding]) -> dict[str, int]:
    summary = {"total": len(findings), "info": 0, "warn": 0, "blocker": 0}
    for finding in findings:
        summary[finding.severity] = summary.get(finding.severity, 0) + 1
    return summary


def blocking_fields(findings: list[Finding]) -> list[str]:
    seen: list[str] = []
    for finding in findings:
        if finding.severity == "blocker" and finding.field not in seen:
            seen.append(finding.field)
    return seen


def changed_fields(findings: list[Finding]) -> list[str]:
    seen: list[str] = []
    for finding in findings:
        if finding.field not in seen:
            seen.append(finding.field)
    return seen
