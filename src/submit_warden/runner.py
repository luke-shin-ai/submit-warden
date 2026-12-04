"""Replaying a fixture end to end without a model.

This is the reproducibility path. It performs the same steps the Deep Agent
performs, in the same order, against the same state file and the same tools.
Only the narration is missing, because narration is the one part a language
model adds. The decision, the evidence hashes, the withdrawal and the
artifacts come out identical on any machine with no API key.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from . import models
from .artifacts import RenderContext, write_artifacts
from .diff_engine import diff_notice
from .execute import execute_action
from .extract import crosscheck_deadline
from .guardrails import scan_directives
from .models import (
    EXECUTED,
    PROPOSED,
    REJECTED,
    WITHDRAWN,
    ActionRequest,
    PriorState,
    evidence_sha256,
    parse_iso,
    portable_path,
    to_iso,
)
from .policy import Prefs
from .repo_gate import build_fix_plan, gate as repo_gate, parse_git_log
from .snapshot import parse_snapshot_file
from .state_machine import decide
from .store import Store


@dataclass
class StepResult:
    index: int
    notice: str
    now: str
    state: str
    reasons: list[str]
    artifact_paths: list[str] = field(default_factory=list)
    execution: dict | None = None
    actions: list[dict] = field(default_factory=list)
    withdrawn: list[dict] = field(default_factory=list)


@dataclass
class RunResult:
    fixture: str
    contest_id: str
    out_dir: str
    steps: list[StepResult]
    submission_blocked: bool
    state: str
    artifacts: list[str] = field(default_factory=list)
    summary_path: str = ""


class TraceWriter:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # A run owns its trace file. Start it empty so a second run of the
        # same fixture replaces the record instead of appending to it.
        self.path.write_text("", encoding="utf-8")
        self.lines = 0

    def write(self, ts: str, event: str, payload: dict[str, Any]) -> None:
        self.lines += 1
        record = {"seq": self.lines, "ts": ts, "event": event, "payload": payload}
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _run_relative(path: str | Path, out: Path) -> str:
    """Where a written file sits, relative to the run it belongs to."""
    try:
        return Path(path).resolve().relative_to(out.resolve()).as_posix()
    except (ValueError, OSError):
        return portable_path(path)


def _base_now(meta: dict) -> datetime:
    raw = meta.get("now")
    if raw:
        return parse_iso(raw)
    steps = meta.get("steps") or []
    if steps and steps[0].get("now"):
        return parse_iso(steps[0]["now"])
    return datetime(2026, 12, 18, 20, 0, tzinfo=models.KST)


def run_fixture(
    fixture_dir: str | Path,
    out_dir: str | Path,
    prefs: Prefs | None = None,
    now_override: str | None = None,
    apply_approvals: bool = True,
    reader=None,
) -> RunResult:
    fixture = Path(fixture_dir)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    meta = _load_json(fixture / "meta.json")
    prefs = prefs or (Prefs.load(fixture / "policy.json") if (fixture / "policy.json").exists() else Prefs())
    contest_id = meta["contest_id"]
    prior = PriorState.from_dict(_load_json(fixture / "prior_state.json"))

    # A replay starts from an empty memory. Keeping the state file from an
    # earlier run lets its open approvals leak into this one, and the same
    # fixture then decides differently the second time it runs.
    db_path = out / "state.sqlite"
    for stale in (db_path, db_path.with_name(db_path.name + "-wal"), db_path.with_name(db_path.name + "-shm")):
        if stale.exists():
            stale.unlink()

    store = Store(db_path)
    now = parse_iso(now_override) if now_override else _base_now(meta)
    store.upsert_contest(prior, to_iso(now))
    trace = TraceWriter(out / "trace.jsonl")
    trace.write(to_iso(now), "run_started", {"fixture": fixture.name, "contest_id": contest_id})

    steps_meta = meta.get("steps") or [{"notice": "notice_01.html"}]
    created_by_step: dict[int, list[dict]] = {}
    results: list[StepResult] = []
    all_artifacts: list[str] = []
    submission_blocked = False
    final_state = ""
    latest_evidence = ""

    for index, step_meta in enumerate(steps_meta, start=1):
        if now_override:
            step_now = parse_iso(now_override)
        elif step_meta.get("now"):
            step_now = parse_iso(step_meta["now"])
        else:
            step_now = now + timedelta(hours=6 * (index - 1))
        now_iso = to_iso(step_now)

        notice_path = fixture / step_meta["notice"]
        notice = parse_snapshot_file(notice_path, contest_id=contest_id, source_id=step_meta.get("source_id", "notice"))
        snapshot_sha = notice.sha256()
        store.record_snapshot(notice, snapshot_sha, str(notice_path))
        # The fixture name is already in this record, so the path inside the
        # fixture is enough and stays the same in every clone.
        trace.write(now_iso, "ingest", {"path": notice_path.relative_to(fixture).as_posix(), "source_id": notice.source_id,
                                        "sha256": snapshot_sha, "deadline": notice.deadline})

        findings = diff_notice(prior, notice)
        directives = scan_directives(notice.body)
        reader_iso = step_meta.get("reader_deadline")
        if reader is not None:
            reading = reader(notice, step_meta)
            trace.write(now_iso, "reader_extraction", reading)
            reader_iso = reading.get("deadline") or reader_iso
        consistency = crosscheck_deadline(
            notice.deadline,
            notice.body,
            reference_year=parse_iso(now_iso).year,
            reader_iso=reader_iso,
        )
        trace.write(now_iso, "diff", {"findings": [f.to_dict() for f in findings]})
        trace.write(now_iso, "guardrail_scan", {"directives": [d.to_dict() for d in directives],
                                                "consistency": consistency})

        decision = decide(
            prior,
            notice,
            findings,
            directives,
            prefs,
            step_now,
            snapshot_sha,
            snapshot_path=portable_path(notice_path),
            consistency=consistency,
        )
        latest_evidence = evidence_sha256(snapshot_sha, findings, portable_path(notice_path))
        trace.write(now_iso, "decision", {"state": decision.state, "reasons": decision.reasons,
                                           "evidence_sha256": latest_evidence})

        for action in decision.actions_created:
            store.save_action(action, now_iso)
        for withdrawn in decision.actions_withdrawn:
            store.update_action_status(
                withdrawn["action_id"], WITHDRAWN, withdrawn.get("reason", ""), now_iso
            )
        created_by_step[index] = [action.to_dict() for action in decision.actions_created]

        # The repo gate is a second, independent block on the same submission.
        if step_meta.get("git_log"):
            log_text = (fixture / step_meta["git_log"]).read_text(encoding="utf-8")
            repo = repo_gate(parse_git_log(log_text))
            trace.write(now_iso, "repo_gate", repo)
            if repo["blocked"]:
                submission_blocked = True
                fix = build_fix_plan(repo["offenders"])
                fix_dir = out / "fix"
                fix_dir.mkdir(parents=True, exist_ok=True)
                (fix_dir / "mailmap.txt").write_text(fix["mailmap"], encoding="utf-8")
                (fix_dir / "rewrite-emails.sh").write_text(fix["rewrite_script"], encoding="utf-8")
                decision.block_reasons.append(repo["message"])
                if not any(action.kind == "fix_commit_emails" for action in decision.actions_created):
                    action = ActionRequest(
                        action_id=models.new_action_id(contest_id, now_iso, "fix_commit_emails"),
                        contest_id=contest_id,
                        kind="fix_commit_emails",
                        status=PROPOSED,
                        fields=["repo"],
                        summary="커밋 작성자 이메일을 정리하고 이력을 다시 씁니다. 정리 전에는 푸시와 제출 링크 생성을 막습니다.",
                        evidence=[{"offenders": repo["offenders"], "fix_dir": _run_relative(fix_dir, out)}],
                        created_at=now_iso,
                        evidence_sha256=latest_evidence,
                    )
                    decision.actions_created.append(action)
                    store.save_action(action, now_iso)
                    created_by_step[index].append(action.to_dict())
                    if decision.state in ("SILENT",):
                        decision.state = "PROPOSED"
                        decision.notify = True
                        decision.reasons.append("제출 링크를 만들기 전에 커밋 이메일을 먼저 정리해야 합니다.")

        step_result = StepResult(
            index=index,
            notice=notice_path.name,
            now=now_iso,
            state=decision.state,
            reasons=decision.reasons,
            actions=[action.to_dict() for action in decision.actions_created],
            withdrawn=decision.actions_withdrawn,
        )

        # Approvals that arrive at this step, possibly for an action from an
        # earlier step. The executor re-checks the evidence before running.
        approvals = [a for a in meta.get("approvals", []) if int(a.get("after_step", 0)) == index]
        if not apply_approvals:
            approvals = []
        for approval in approvals:
            target_step = int(approval.get("target_step", index))
            targets = created_by_step.get(target_step, [])
            if not targets:
                continue
            target = targets[0]
            stored = store.get_action(target["action_id"])
            current = store.get_action(target["action_id"])
            if stored and stored["status"] != PROPOSED:
                step_result.execution = {
                    "executed": False,
                    "status": stored["status"],
                    "reason": "이미 철회된 요청이라 실행하지 않았습니다.",
                }
                trace.write(now_iso, "approval_ignored",
                            {"action_id": target["action_id"], "status": stored["status"]})
                continue
            answer = approval.get("decision", "approve")
            if answer == "approve":
                artifacts_dir = out / "artifacts" / notice.contest_id

                def write(data: dict) -> None:
                    decision.state = EXECUTED
                    ctx = RenderContext(
                        prior=prior,
                        notice=notice,
                        decision=decision,
                        now=now_iso,
                        source_path=portable_path(notice_path),
                        prefs=prefs,
                    )
                    written = write_artifacts(artifacts_dir, decision.artifact_kinds, ctx)
                    step_result.artifact_paths.extend(written)
                    all_artifacts.extend(written)

                execution = execute_action(store, target, latest_evidence, now_iso, executor=write)
                step_result.execution = execution
                trace.write(now_iso, "approval", {"action_id": target["action_id"], "answer": answer,
                                                  "execution": execution})
                if execution["status"] == WITHDRAWN:
                    decision.actions_withdrawn.append(
                        {**target, "status": WITHDRAWN, "reason": execution["reason"]}
                    )
                    decision.state = WITHDRAWN
            else:
                status = REJECTED if answer == "reject" else WITHDRAWN
                store.update_action_status(target["action_id"], status, approval.get("note", ""), now_iso)
                store.set_preference("last_rejection_note", approval.get("note", ""))
                step_result.execution = {"executed": False, "status": status, "reason": approval.get("note", "")}
                trace.write(now_iso, "approval", {"action_id": target["action_id"], "answer": answer,
                                                  "status": status})

        results.append(step_result)
        final_state = decision.state
        trace.write(now_iso, "step_finished", {"state": decision.state,
                                                "artifacts": [_run_relative(path, out) for path in step_result.artifact_paths]})

        # Roll the notice into the state the next step compares against.
        prior = PriorState(
            contest_id=contest_id,
            name=notice.title or prior.name,
            deadline=notice.deadline,
            eligibility=notice.eligibility,
            required_fields=notice.required_fields,
            submission_status=prior.submission_status,
            locked_sha=prior.locked_sha,
            body=notice.body,
            last_notice_sha256=snapshot_sha,
            open_actions=store.open_actions(contest_id),
        )
        store.upsert_contest(prior, now_iso)
        now = step_now

    summary = {
        "fixture": fixture.name,
        "title": meta.get("title", ""),
        "contest_id": contest_id,
        "state": final_state,
        "expect_state": meta.get("expect_state"),
        "submission_blocked": submission_blocked,
        "artifacts": [_run_relative(path, out) for path in all_artifacts],
        "steps": [
            {
                "index": step.index,
                "notice": step.notice,
                "now": step.now,
                "state": step.state,
                "reasons": step.reasons,
                "actions": step.actions,
                "withdrawn": step.withdrawn,
                "execution": step.execution,
                "artifacts": [_run_relative(path, out) for path in step.artifact_paths],
            }
            for step in results
        ],
    }
    summary_path = out / "summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    trace.write(to_iso(now), "run_finished", {"state": final_state,
                                             "artifacts": [_run_relative(path, out) for path in all_artifacts]})
    store.close()

    return RunResult(
        fixture=fixture.name,
        contest_id=contest_id,
        out_dir=str(out),
        steps=results,
        submission_blocked=submission_blocked,
        state=final_state,
        artifacts=all_artifacts,
        summary_path=str(summary_path),
    )
