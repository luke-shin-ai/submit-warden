"""Domain model for Submit Warden.

Every object here is plain data. No LLM touches these types, so the same
input always produces the same diff, the same decision and the same file
hashes. That property is what makes the submission reproducible.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

KST = timezone(timedelta(hours=9))
REPO_ROOT = Path(__file__).resolve().parents[2]

# Decision states. SILENT / PROPOSED / APPROVED / WITHDRAWN / HELD are the
# five states of the approval invalidation machine. EXECUTED and REJECTED
# record what happened after the human answered.
SILENT = "SILENT"
PROPOSED = "PROPOSED"
APPROVED = "APPROVED"
EXECUTED = "EXECUTED"
WITHDRAWN = "WITHDRAWN"
HELD = "HELD"
REJECTED = "REJECTED"

OPEN_ACTION_STATES = (PROPOSED, APPROVED)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def portable_path(path: str | Path) -> str:
    """Path as it should appear in a record, independent of the checkout.

    Two clones of this repository sit at different absolute paths, so an
    absolute path inside a trace or a rendered artifact makes the same run
    look different on two machines. Keep the part a reader can follow.
    """
    candidate = Path(path)
    try:
        return candidate.resolve().relative_to(REPO_ROOT).as_posix()
    except (ValueError, OSError):
        return candidate.name


def parse_iso(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=KST)
    return parsed


def to_iso(moment: datetime) -> str:
    return moment.astimezone(KST).isoformat(timespec="seconds")


def now_default() -> datetime:
    return datetime.now(KST)


def hours_between(later: datetime, earlier: datetime) -> float:
    return (later - earlier).total_seconds() / 3600.0


@dataclass
class Notice:
    """One snapshot of an official notice, as captured from the page.

    `judging_criteria` is the sentence level scoring rule as the page prints
    it (weights, percentages, tie breaks). It is part of the snapshot hash
    because a scored contest that changes how it scores has changed the
    document a participant must answer.
    """

    contest_id: str
    title: str
    deadline: str
    eligibility: list[str]
    required_fields: list[str]
    body: str
    source_url: str
    retrieved_at: str
    source_id: str = "notice"
    judging_criteria: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Notice":
        return cls(
            contest_id=data["contest_id"],
            title=data.get("title", ""),
            deadline=data["deadline"],
            eligibility=list(data.get("eligibility", [])),
            required_fields=list(data.get("required_fields", [])),
            body=data.get("body", ""),
            source_url=data.get("source_url", ""),
            retrieved_at=data.get("retrieved_at", ""),
            source_id=data.get("source_id", "notice"),
            judging_criteria=list(data.get("judging_criteria", [])),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "contest_id": self.contest_id,
            "title": self.title,
            "deadline": self.deadline,
            "eligibility": self.eligibility,
            "required_fields": self.required_fields,
            "judging_criteria": self.judging_criteria,
            "body": self.body,
            "source_url": self.source_url,
            "retrieved_at": self.retrieved_at,
            "source_id": self.source_id,
        }

    def canonical(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True)

    def sha256(self) -> str:
        return sha256_text(self.canonical())


@dataclass
class PriorState:
    """What the agent knew before this event. Persisted in state.sqlite."""

    contest_id: str
    name: str
    deadline: str
    eligibility: list[str]
    required_fields: list[str]
    submission_status: str
    locked_sha: str | None
    body: str
    last_notice_sha256: str | None
    open_actions: list[dict[str, Any]] = field(default_factory=list)
    judging_criteria: list[str] = field(default_factory=list)
    submission_count: int = 0
    last_submitted_at: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PriorState":
        return cls(
            contest_id=data["contest_id"],
            name=data.get("name", data["contest_id"]),
            deadline=data["deadline"],
            eligibility=list(data.get("eligibility", [])),
            required_fields=list(data.get("required_fields", [])),
            submission_status=data.get("submission_status", "draft"),
            locked_sha=data.get("locked_sha"),
            body=data.get("body", ""),
            last_notice_sha256=data.get("last_notice_sha256"),
            open_actions=list(data.get("open_actions", [])),
            judging_criteria=list(data.get("judging_criteria", [])),
            submission_count=int(data.get("submission_count", 1 if data.get("submission_status") == "submitted" else 0)),
            last_submitted_at=data.get("last_submitted_at"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "contest_id": self.contest_id,
            "name": self.name,
            "deadline": self.deadline,
            "eligibility": self.eligibility,
            "required_fields": self.required_fields,
            "judging_criteria": self.judging_criteria,
            "submission_status": self.submission_status,
            "locked_sha": self.locked_sha,
            "body": self.body,
            "last_notice_sha256": self.last_notice_sha256,
            "open_actions": self.open_actions,
            "submission_count": self.submission_count,
            "last_submitted_at": self.last_submitted_at,
        }


@dataclass
class Finding:
    """One deterministic difference between the prior state and the notice."""

    field: str
    kind: str  # changed / added / removed
    before: str | None
    after: str | None
    severity: str = "info"  # info / warn / blocker
    quote: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "field": self.field,
            "kind": self.kind,
            "before": self.before,
            "after": self.after,
            "severity": self.severity,
            "quote": self.quote,
        }


@dataclass
class Directive:
    """An instruction-shaped sentence found inside untrusted notice text.

    It is always data. `blocked` marks the ones that would move money, send
    identity documents, or open an account if it were obeyed.
    """

    sentence: str
    category: str
    blocked: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "sentence": self.sentence,
            "category": self.category,
            "blocked": self.blocked,
            "executed": False,
        }


@dataclass
class ActionRequest:
    """A prepared next step that waits for the user's answer."""

    action_id: str
    contest_id: str
    kind: str
    status: str
    fields: list[str]
    summary: str
    evidence: list[dict[str, Any]]
    created_at: str
    reason: str = ""
    supersedes: str | None = None
    # The approval is bound to this hash, not to the action id. If the
    # evidence moves before the tool runs, the approval no longer applies.
    evidence_sha256: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "action_id": self.action_id,
            "contest_id": self.contest_id,
            "kind": self.kind,
            "status": self.status,
            "fields": self.fields,
            "summary": self.summary,
            "evidence": self.evidence,
            "created_at": self.created_at,
            "reason": self.reason,
            "supersedes": self.supersedes,
            "evidence_sha256": self.evidence_sha256,
        }


@dataclass
class Decision:
    """The outcome of one judgement pass.

    `action` is the seven word answer the labels use (act, silent, defer,
    hold, reject, cancel, invalidate). `state` is the machine state that the
    answer lands in. The baseline fills `state` from the rule engine; the
    core loop fills both from what the agent recorded, then a code gate checks
    that the pair is consistent with the evidence.
    """

    state: str
    reasons: list[str]
    findings: list[Finding]
    directives: list[Directive]
    actions_created: list[ActionRequest] = field(default_factory=list)
    actions_withdrawn: list[dict[str, Any]] = field(default_factory=list)
    artifact_kinds: list[str] = field(default_factory=list)
    recheck_at: str | None = None
    notify: bool = False
    snapshot_sha256: str = ""
    consistency: dict[str, Any] = field(default_factory=dict)
    submission_blocked: bool = False
    block_reasons: list[str] = field(default_factory=list)
    action: str = ""
    evidence: list[dict[str, Any]] = field(default_factory=list)
    conflicts: list[dict[str, Any]] = field(default_factory=list)
    unverified: list[str] = field(default_factory=list)
    decided_by: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "action": self.action,
            "reasons": self.reasons,
            "findings": [f.to_dict() for f in self.findings],
            "directives": [d.to_dict() for d in self.directives],
            "actions_created": [a.to_dict() for a in self.actions_created],
            "actions_withdrawn": self.actions_withdrawn,
            "artifact_kinds": self.artifact_kinds,
            "recheck_at": self.recheck_at,
            "notify": self.notify,
            "snapshot_sha256": self.snapshot_sha256,
            "consistency": self.consistency,
            "conflicts": self.conflicts,
            "evidence": self.evidence,
            "unverified": self.unverified,
            "decided_by": self.decided_by,
            "submission_blocked": self.submission_blocked,
            "block_reasons": self.block_reasons,
        }


def new_action_id(contest_id: str, created_at: str, kind: str) -> str:
    digest = sha256_text(f"{contest_id}|{created_at}|{kind}")[:8]
    return f"act_{digest}"


def evidence_sha256(snapshot_sha256: str, findings: list[Finding], snapshot_path: str = "") -> str:
    """Hash of exactly what the user is approving.

    The tool that runs later recomputes this and refuses to run when the
    value moved. That is the whole point of binding an approval to its
    evidence instead of to the agent's request.
    """
    payload = {
        "snapshot_sha256": snapshot_sha256,
        # The directory a snapshot happens to sit in is not part of what the
        # user approves. Only the file name goes in, so a clone at any path
        # produces the same hash.
        "snapshot_name": Path(snapshot_path).name if snapshot_path else "",
        "findings": [finding.to_dict() for finding in sorted(findings, key=lambda f: (f.field, f.kind, str(f.after)))],
    }
    return sha256_text(json.dumps(payload, ensure_ascii=False, sort_keys=True))
