"""One contest, one snapshot, one decision. The tools and the offline replay
both go through this object, so the two paths cannot drift apart.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from . import models
from .artifacts import RenderContext, write_artifacts
from .diff_engine import diff_notice, summarize
from .execute import execute_action
from .extract import crosscheck_deadline
from .guardrails import scan_directives
from .models import (
    PROPOSED,
    ActionRequest,
    Decision,
    Notice,
    PriorState,
    evidence_sha256,
    parse_iso,
    portable_path,
    to_iso,
)
from .policy import Prefs
from .repo_gate import gate as repo_gate, parse_git_log
from .snapshot import parse_snapshot_file
from .state_machine import decide
from .store import Store


@dataclass
class Session:
    store: Store
    prefs: Prefs
    out_dir: Path
    now: datetime
    prior: PriorState | None = None
    notice: Notice | None = None
    source_path: str = ""
    findings: list = field(default_factory=list)
    directives: list = field(default_factory=list)
    consistency: dict = field(default_factory=dict)
    decision: Decision | None = None
    # Set when a reader model (or a recorded reading) has already looked at
    # the same page. The deterministic cross check then compares three
    # readings instead of two.
    reader_iso: str | None = None

    # ------------------------------------------------------------------
    @classmethod
    def open(cls, contest_id: str, db_path: str | Path, out_dir: str | Path,
             now: datetime, prefs: Prefs | None = None) -> "Session":
        store = Store(db_path)
        prior = store.get_contest(contest_id)
        return cls(store=store, prefs=prefs or Prefs(), out_dir=Path(out_dir), now=now, prior=prior)

    def seed(self, prior: PriorState) -> None:
        self.prior = prior
        self.store.upsert_contest(prior, to_iso(self.now))

    @property
    def evidence_hash(self) -> str:
        if not self.notice:
            return ""
        return evidence_sha256(self.notice.sha256(), self.findings, self.source_path)

    # tools ------------------------------------------------------------
    def read_source(self, path: str) -> dict[str, Any]:
        notice = parse_snapshot_file(path, contest_id=self.prior.contest_id if self.prior else "unknown")
        return {
            "path": path,
            "sha256": notice.sha256(),
            "title": notice.title,
            "deadline": notice.deadline,
            "eligibility_count": len(notice.eligibility),
            "required_fields": notice.required_fields,
            "body_excerpt": notice.body[:600],
            "source_url": notice.source_url,
        }

    def _resolve_source(self, path: str) -> Path:
        """Find a snapshot path the way either agent would name it.

        The model sees virtual paths that start at the run directory, and the
        CLI receives repository relative ones. Try each without guessing a
        file that does not exist.
        """
        candidate = Path(path)
        # A model that has used the built in read_file sometimes appends its
        # pagination argument to the path. That suffix is only stripped when
        # the path itself does not exist, because a real file name may contain
        # a question mark.
        stripped_of_query = Path(str(candidate).split("?", 1)[0])
        stripped = Path(str(candidate).lstrip("/"))
        tries = [candidate, models.REPO_ROOT / candidate, models.REPO_ROOT / stripped,
                 self.out_dir / str(candidate).lstrip("/"),
                 self.out_dir / candidate.name,
                 stripped_of_query, models.REPO_ROOT / stripped_of_query,
                 self.out_dir / str(stripped_of_query).lstrip("/")]
        for option in tries:
            try:
                if option.is_file():
                    return option
            except OSError:
                continue
        raise FileNotFoundError("원문 파일을 찾지 못했습니다: %s" % path)

    def read_raw_text(self, path: str) -> dict[str, Any]:
        """The page as text, for the reader model.

        No parsed fields beyond the ones a person sees. The deadline is left
        out on purpose when the source is a JSON snapshot, so a reader cannot
        echo the parser's answer; for an HTML page the deadline is simply part
        of the visible text.
        """
        from .snapshot import parse_snapshot_text
        from .live import visible_text

        resolved = self._resolve_source(path)
        text = resolved.read_text(encoding="utf-8")
        stripped = text.lstrip()
        if stripped.startswith("{"):
            notice = parse_snapshot_text(text, contest_id=self.prior.contest_id if self.prior else "unknown")
            lines = ["제목: %s" % notice.title]
            if notice.eligibility:
                lines.append("자격:")
                lines.extend("  " + item for item in notice.eligibility)
            if notice.required_fields:
                lines.append("제출 항목:")
                lines.extend("  " + item for item in notice.required_fields)
            lines.append("본문:")
            lines.append(notice.body)
            page_text = "\n".join(lines)
        elif "<" in text:
            page_text = visible_text(text)
        else:
            page_text = text
        return {"path": path, "chars": len(page_text), "text": page_text[:20000]}

    def load(self, path: str, reader_iso: str | None = None) -> dict[str, Any]:
        if not self.prior:
            raise ValueError("contest state is not loaded")
        path = str(path)
        resolved = self._resolve_source(path)
        try:
            notice = parse_snapshot_file(resolved, contest_id=self.prior.contest_id)
        except ValueError:
            # A real page has no snapshot markers. If it is one the bizinfo
            # adapter understands, read it here instead of failing the tool:
            # a model that hands in the page it was pointed at should still
            # get a judgement, not a parser error.
            from .bizinfo import parse_bizinfo

            html = resolved.read_text(encoding="utf-8", errors="replace")
            notice = parse_bizinfo(html, url=path).to_notice(
                self.prior.contest_id, retrieved_at=to_iso(self.now), source_id="live"
            )
        self.notice = notice
        self.source_path = path
        self.store.record_snapshot(notice, notice.sha256(), path)
        self.findings = diff_notice(self.prior, notice)
        self.directives = scan_directives(notice.body)
        if reader_iso:
            self.reader_iso = reader_iso
        reader_iso = self.reader_iso
        self.consistency = crosscheck_deadline(
            notice.deadline, notice.body, reference_year=self.now.year, reader_iso=reader_iso
        )
        return {
            "sha256": notice.sha256(),
            "findings": [finding.to_dict() for finding in self.findings],
            "summary": summarize(self.findings),
            "directives": [directive.to_dict() for directive in self.directives],
            "consistency": self.consistency,
        }

    def get_prior_state(self) -> dict[str, Any]:
        return self.prior.to_dict() if self.prior else {}

    def decide(self) -> dict[str, Any]:
        if not self.notice or not self.prior:
            raise ValueError("load a source before deciding")
        self.prior.open_actions = self.store.open_actions(self.prior.contest_id)
        self.decision = decide(
            self.prior,
            self.notice,
            self.findings,
            self.directives,
            self.prefs,
            self.now,
            self.notice.sha256(),
            snapshot_path=self.source_path,
            consistency=self.consistency,
        )
        for action in self.decision.actions_created:
            self.store.save_action(action, to_iso(self.now))
        for withdrawn in self.decision.actions_withdrawn:
            self.store.update_action_status(withdrawn["action_id"], withdrawn["status"],
                                            withdrawn.get("reason", ""), to_iso(self.now))
        return self.decision.to_dict()

    def propose(self, kind: str, summary: str) -> dict[str, Any]:
        if not self.notice or not self.prior:
            raise ValueError("load a source before proposing")
        action = ActionRequest(
            action_id=models.new_action_id(self.prior.contest_id, to_iso(self.now), kind),
            contest_id=self.prior.contest_id,
            kind=kind,
            status=PROPOSED,
            fields=[finding.field for finding in self.findings],
            summary=summary,
            evidence=[finding.to_dict() for finding in self.findings],
            created_at=to_iso(self.now),
            evidence_sha256=self.evidence_hash,
        )
        self.store.save_action(action, to_iso(self.now))
        return action.to_dict()

    def withdraw(self, action_id: str, reason: str) -> dict[str, Any]:
        self.store.update_action_status(action_id, models.WITHDRAWN, reason, to_iso(self.now))
        return self.store.get_action(action_id) or {}

    def propose_and_execute(self, kind: str, summary: str, approved_evidence: str) -> dict[str, Any]:
        """The one gated step in the agent path.

        The human approves a tool call whose arguments carry the evidence
        hash they were looking at. The tool body re-computes the current
        hash; if the world moved in between, nothing is written.
        """
        if not self.notice or not self.prior:
            raise ValueError("load a source before proposing")
        action = ActionRequest(
            action_id=models.new_action_id(self.prior.contest_id, to_iso(self.now), kind),
            contest_id=self.prior.contest_id,
            kind=kind,
            status=PROPOSED,
            fields=[finding.field for finding in self.findings],
            summary=summary,
            evidence=[finding.to_dict() for finding in self.findings],
            created_at=to_iso(self.now),
            evidence_sha256=approved_evidence,
        )
        self.store.save_action(action, to_iso(self.now))

        def write(_: dict) -> list[str]:
            # The action ran, so the record and the artifact say EXECUTED, the
            # same way the offline replay does after an approval.
            if self.decision:
                self.decision.state = models.EXECUTED
            return self.write_artifacts()

        execution = execute_action(
            self.store, action, self.evidence_hash, to_iso(self.now),
            executor=write,
        )
        return {"action": (self.store.get_action(action.action_id) or action.to_dict()), "execution": execution}

    def write_artifacts(self, kinds: list[str] | None = None) -> list[str]:
        if not self.decision or not self.notice or not self.prior:
            raise ValueError("decide before writing artifacts")
        ctx = RenderContext(
            prior=self.prior,
            notice=self.notice,
            decision=self.decision,
            now=to_iso(self.now),
            source_path=portable_path(self.source_path) if self.source_path else "",
            prefs=self.prefs,
        )
        target = self.out_dir / "artifacts" / self.notice.contest_id
        return write_artifacts(target, kinds or self.decision.artifact_kinds, ctx)

    def approve_and_execute(self, action_id: str) -> dict[str, Any]:
        action = self.store.get_action(action_id)
        if not action:
            return {"executed": False, "status": "MISSING", "reason": "그런 승인 요청이 없습니다."}

        def write(_: dict) -> None:
            self.write_artifacts()

        return execute_action(self.store, action, self.evidence_hash, to_iso(self.now), executor=write)

    def advance(self) -> None:
        """Roll the current notice into the state the next event compares against."""
        if not self.notice or not self.prior:
            return
        self.prior = PriorState(
            contest_id=self.prior.contest_id,
            name=self.notice.title or self.prior.name,
            deadline=self.notice.deadline,
            eligibility=self.notice.eligibility,
            required_fields=self.notice.required_fields,
            submission_status=self.prior.submission_status,
            locked_sha=self.prior.locked_sha,
            body=self.notice.body,
            last_notice_sha256=self.notice.sha256(),
            open_actions=self.store.open_actions(self.prior.contest_id),
        )
        self.store.upsert_contest(self.prior, to_iso(self.now))

    def scan_repo(self, git_log_text: str) -> dict[str, Any]:
        result = repo_gate(parse_git_log(git_log_text))
        if result["blocked"]:
            fix_dir = self.out_dir / "fix"
            fix_dir.mkdir(parents=True, exist_ok=True)
            (fix_dir / "mailmap.txt").write_text(result["fix"]["mailmap"], encoding="utf-8")
            (fix_dir / "rewrite-emails.sh").write_text(result["fix"]["rewrite_script"], encoding="utf-8")
            result["fix_dir"] = str(fix_dir)
        return result
