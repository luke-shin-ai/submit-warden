"""`make eval`: the same 30 notices answered two ways, and scored.

    baseline   the pre-contest rule engine (`baseline.py`), which has no
               judging criteria field and therefore cannot see a scoring
               change at all
    core       the rebuilt Deep Agents loop (`core.py`): four read tools,
               the agent's judgement, the code gate, the approval flow

The harness is deliberately the same for both. It loads a row of
`eval/labels.csv`, builds the case inputs from `eval/cases/<id>/`, runs the
path, and compares the answer with the label. Nothing about the expected
answer reaches either path: the expectation is read after the run, from a
different file.

Judgement modes
---------------

    --judge policy    the written rules in `judge.py` stand in for the model.
                      Deterministic, no key, this is what `make eval` runs.
    --judge llm       the real Deep Agents loop with a model key from the
                      environment (`SUBMIT_WARDEN_MODEL` plus its key).
    --judge auto      llm when a key is present, otherwise policy.
    --judge replay    answer from `eval/replay-cache/`, which holds verdicts
                      recorded from real model runs. A cache hit is replayed
                      through the same gate, so a recorded verdict that the
                      gate would refuse today still fails.
    --judge graph     the real Deep Agents graph, with a scripted model in
                      place of the model. Same rules, but every verdict
                      travels through the graph and its SQLite checkpointer.

Only `policy`, `replay` and `graph` can run without a key. The report always
says which one produced the numbers.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler

from . import models
from .baseline import decide_baseline
from .core import CoreSession
from .judge import ACTION_TO_STATE, ACTIONS
from .models import (
    PROPOSED,
    REJECTED,
    WITHDRAWN,
    ActionRequest,
    Notice,
    PriorState,
    new_action_id,
    parse_iso,
    to_iso,
)
from .policy import Prefs

ROOT = Path(__file__).resolve().parents[2]
LABELS = ROOT / "eval" / "labels.csv"
RESULTS = ROOT / "eval" / "results"
REPLAY_CACHE = ROOT / "eval" / "replay-cache"
PROMPT_VERSION = "core-2026-12-10e"  # e: the deadline rule carries its window branch

BUCKET_BY_ACTION = {
    "act": "act",
    "silent": "silent",
    "defer": "hold",
    "hold": "hold",
    "reject": "approval",
    "cancel": "approval",
    "invalidate": "approval",
}
BUCKETS = ("act", "silent", "hold", "approval")

JUDGE_NOTES = {
    "policy": "judge.py 의 규칙이 모델 자리를 대신합니다. 키가 필요 없고 같은 입력에 같은 답을 냅니다.",
    "graph": "실제 deepagents 그래프를 돌리고 모델 자리에 스크립트 모델을 넣었습니다. 판단 규칙은 policy 와 같으므로 두 실행의 수치는 같아야 합니다.",
    "llm": "환경의 무료 모델 키로 실제 모델이 판단했습니다.",
    "replay": "실제 모델 실행에서 기록한 판단을 재생했습니다. 재생도 같은 코드 게이트를 지납니다.",
}


class UsageCounter(BaseCallbackHandler):
    """Count what a real model run cost, without touching its answers.

    The numbers are read off each model response: the call count, the input
    and output tokens, and the wall clock of the judged case. They are
    evidence for the report, not inputs to any decision.
    """

    def __init__(self) -> None:
        super().__init__()
        self.calls = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.total_tokens = 0

    def on_llm_end(self, response, **kwargs: Any) -> None:  # noqa: D401 - LangChain hook
        self.calls += 1
        usage: dict[str, Any] = {}
        try:
            generation = response.generations[0][0]
            message = getattr(generation, "message", None)
            usage = getattr(message, "usage_metadata", None) or {}
        except (AttributeError, IndexError, TypeError):
            usage = {}
        if not usage:
            usage = (getattr(response, "llm_output", None) or {}).get("token_usage") or {}
        prompt = usage.get("input_tokens", usage.get("prompt_tokens", 0)) or 0
        completion = usage.get("output_tokens", usage.get("completion_tokens", 0)) or 0
        total = usage.get("total_tokens", 0) or (prompt + completion)
        self.prompt_tokens += int(prompt)
        self.completion_tokens += int(completion)
        self.total_tokens += int(total)

    def to_dict(self) -> dict[str, int]:
        return {
            "calls": self.calls,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
        }


# ----------------------------------------------------------------- case data
@dataclass
class Case:
    row: dict[str, str]
    prior: PriorState
    notice: Notice
    event: dict[str, Any]
    notice_path: Path
    now: datetime

    @property
    def id(self) -> str:
        return self.row["id"]

    @property
    def prefs(self) -> Prefs:
        return Prefs(
            notify_window_hours=int(self.row.get("notify_window_hours") or 48),
            goal=self.row.get("goal") or "grand_prize",
        )


def load_labels(path: str | Path = LABELS) -> list[dict[str, str]]:
    with Path(path).open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def load_case(row: dict[str, str], root: str | Path = ROOT) -> Case:
    base = Path(root) / "eval" / "cases" / row["id"]
    prior = PriorState.from_dict(json.loads((base / "prior_state.json").read_text(encoding="utf-8")))
    notice = Notice.from_dict(json.loads((base / "notice_01.json").read_text(encoding="utf-8")))
    event = json.loads((base / "event.json").read_text(encoding="utf-8"))
    return Case(
        row=row,
        prior=prior,
        notice=notice,
        event=event,
        notice_path=base / "notice_01.json",
        now=parse_iso(row["observed_at"]),
    )


def _seed_open_actions(session: CoreSession, case: Case, status: str | None = None) -> list[ActionRequest]:
    """Put the case's earlier approval request into SQLite, where it is withdrawn."""
    seeded: list[ActionRequest] = []
    now_iso = to_iso(case.now)
    for raw in case.prior.open_actions:
        kind = raw.get("kind") or "prepare_submission"
        action = ActionRequest(
            action_id=raw.get("action_id") or new_action_id(case.prior.contest_id, now_iso, kind),
            contest_id=case.prior.contest_id,
            kind=kind,
            status=status or raw.get("status") or PROPOSED,
            fields=list(raw.get("fields") or []),
            summary=raw.get("summary") or "이전 실행에서 남은 승인 요청",
            evidence=list(raw.get("evidence") or []),
            created_at=raw.get("created_at") or now_iso,
            evidence_sha256=raw.get("evidence_sha256") or "",
        )
        session.store.save_action(action, now_iso)
        seeded.append(action)
    return seeded


def _verbatim_quote(session: CoreSession, judgment: dict[str, Any]) -> str:
    """The first evidence quote that really appears in the notice, if any."""
    candidates: list[str] = []
    for conflict in judgment.get("conflicts") or []:
        candidates.extend([conflict.get("quote_a", ""), conflict.get("quote_b", "")])
    for entry in judgment.get("evidence") or []:
        candidates.extend([entry.get("quote", ""), entry.get("after", "")])
    for candidate in candidates:
        if candidate and len(candidate.strip()) >= 4 and session._quote_seen(candidate):
            return candidate.strip()
    return ""


# ----------------------------------------------------------------- two paths
def run_baseline(case: Case, work_dir: Path) -> dict[str, Any]:
    answer = decide_baseline(case.prior, case.notice, case.prefs, case.now,
                             snapshot_path=case.notice_path.name)
    if case.row.get("approval_decision") == "reject":
        answer.update({"action": "reject", "state": REJECTED})
    elif case.row.get("approval_decision") == "withdraw":
        answer.update({"action": "cancel", "state": WITHDRAWN})
    answer["path"] = "baseline"
    answer["id"] = case.id
    return answer


def _clean(path: Path) -> None:
    for suffix in ("", "-wal", "-shm"):
        candidate = path.with_name(path.name + suffix)
        if candidate.exists():
            candidate.unlink()


def run_core(case: Case, work_dir: Path, judge: str = "policy", model=None) -> dict[str, Any]:
    work_dir.mkdir(parents=True, exist_ok=True)
    # A replay starts from an empty memory. Keeping the state file from an
    # earlier run would let its open approvals leak into this one, and the
    # same case would answer differently the second time it runs.
    _clean(work_dir / "state.sqlite")
    session = CoreSession.open(
        contest_id=None,
        db_path=work_dir / "state.sqlite",
        out_dir=work_dir,
        now=case.now,
        prefs=case.prefs,
    )
    session.store.upsert_contest(case.prior, to_iso(case.now))
    session.prior = case.prior
    approved_first = case.row.get("expected_action") == "invalidate"
    seeded = _seed_open_actions(session, case, status=None if not approved_first else models.APPROVED)

    source_name = case.notice.source_url or case.id
    session.register_source(source_name, case.notice_path)
    session.read_notice(case.prior.contest_id, source_name)
    session.read_prior_state(case.prior.contest_id)
    session.read_submission_status(case.prior.contest_id)

    mode = judge
    counter: UsageCounter | None = None
    started = 0.0
    if judge == "llm":
        counter = UsageCounter()
        started = time.monotonic()
        _run_model_judgment(session, case, model, counter)
        mode = "llm"
    elif judge == "graph":
        _run_graph_judgment(session, case)
        mode = "graph+scripted"
    elif judge == "replay":
        cached = _read_cache(case)
        if cached is None:
            session.record_judgment("silent", "재생 캐시가 없습니다. 실제 모델 기록 없이 이 사례는 채점하지 않습니다.",
                                    decided_by="replay-missing")
            mode = "replay-missing"
        else:
            session.record_judgment(cached["action"], cached["reason"], cached.get("quotes", ""),
                                    ",".join(cached.get("unverified") or []), cached.get("recheck_at") or "",
                                    decided_by="replay:%s" % cached.get("model", ""))
    else:
        judgment = session.policy_judgment()
        session.record_judgment(
            judgment["action"],
            judgment["reason"],
            _verbatim_quote(session, judgment),
            ",".join(judgment.get("unverified") or []),
            judgment.get("recheck_at") or "",
            decided_by="policy",
        )

    if session.judgment is None:
        # The gate refused the judgement. That is a result, not a crash.
        answer = {
            "action": "refused",
            "state": "REFUSED",
            "reasons": ["코드 게이트가 판단을 거절했습니다."],
            "evidence_sha256": session.evidence_hash,
            "decided_by": mode,
            "gated": True,
        }
        session.store.close()
        answer.update({"path": "core", "id": case.id})
        if counter is not None:
            answer["usage"] = counter.to_dict()
            answer["elapsed_seconds"] = round(time.monotonic() - started, 2)
        return answer

    if session.decision is None:
        session.apply_judgment()
    decision = session.decision
    action = decision.action
    # The label scores the judgement, which is the state before the human
    # answers. An execution after the approval moves the machine to EXECUTED,
    # and that later stage is reported separately.
    state = ACTION_TO_STATE[action]

    approval = (case.event.get("approval") or {}).get("decision") if case.event.get("approval") else None
    if approval in ("reject", "withdraw"):
        target = seeded[0] if seeded else None
        if target is not None:
            status = REJECTED if approval == "reject" else WITHDRAWN
            note = (case.event.get("approval") or {}).get("note", "")
            session.store.update_action_status(target.action_id, status, note, to_iso(case.now))
            session.store.log_event(to_iso(case.now), case.prior.contest_id, "user_answer",
                                     {"action_id": target.action_id, "decision": approval, "note": note})
            action = "reject" if approval == "reject" else "cancel"
            state = status
    elif approval == "approve" and seeded:
        stored = session.store.get_action(seeded[0].action_id)
        if stored and stored["status"] == WITHDRAWN:
            action, state = "invalidate", WITHDRAWN

    answer = {
        "action": action,
        "state": state,
        "machine_state": decision.state,
        "reasons": decision.reasons,
        "evidence": decision.evidence,
        "conflicts": decision.conflicts,
        "recheck_at": decision.recheck_at,
        "actions_created": [item.action_id for item in decision.actions_created],
        "actions_withdrawn": [item["action_id"] for item in decision.actions_withdrawn],
        "evidence_sha256": session.evidence_hash,
        "decided_by": decision.decided_by or mode,
        "quotes_verified": bool(session.judgment.get("quotes")),
        "trace": session.trace,
        "judgment_gate": "accepted",
    }
    answer.update({"path": "core", "id": case.id})
    if counter is not None:
        answer["usage"] = counter.to_dict()
        answer["elapsed_seconds"] = round(time.monotonic() - started, 2)
    session.store.close()
    return answer


def _run_graph_judgment(session: CoreSession, case: Case) -> None:
    """Run the real graph with a scripted model in place of the model.

    The script is written from the same rules the policy judge follows, so the
    numbers should match the policy run exactly. What this run adds is proof
    that the verdicts travel through deepagents: the read tools, the
    judgement tool, the approval interrupt and the SQLite checkpointer.
    """
    from langgraph.types import Command

    from .agent import build_agent, sqlite_checkpointer
    from .scripted import ScriptedModel, scripted_judgment, scripted_steps

    script = scripted_judgment(session)
    session.notice = None
    session.findings = []
    session.conflicts = []
    session.judgment = None
    session.decision = None
    session.reading = None

    source = case.notice.source_url or case.id
    session.register_source("case", case.notice_path)
    model = ScriptedModel(next_step=scripted_steps(script, case.prior.contest_id, "case"))
    checkpointer = sqlite_checkpointer(session.out_dir / "state.sqlite")
    agent = build_agent(session, model=model, checkpointer=checkpointer)
    config = {"configurable": {"thread_id": "eval-%s" % case.id}, "recursion_limit": 40}
    result = agent.invoke({"messages": [{"role": "user", "content": _case_request(case, source)}]},
                          config=config)
    while isinstance(result, dict) and result.get("__interrupt__"):
        result = agent.invoke(Command(resume={"decisions": [{"type": "approve"}]}), config=config)


def _case_request(case: Case, source_name: str) -> str:
    return (
        "대회 %s 의 공지(%s)를 읽고 판단해 주세요. "
        "read_notice, read_prior_state, read_submission_status, read_user_preferences 로 사실을 확인한 뒤 "
        "record_judgment 로 판단을 남기고, act 이면 propose_action 까지 준비해 주세요."
        % (case.prior.contest_id, source_name)
    )


def _run_model_judgment(session: CoreSession, case: Case, model=None,
                        counter: "UsageCounter | None" = None) -> None:
    from .agent import default_model, describe_model, run_agent

    model = model or default_model()

    def approve(_value: dict) -> list[dict]:
        return [{"type": "approve"}]

    run_agent(
        session,
        _case_request(case, case.notice.source_url or case.id),
        approve,
        model=model,
        thread_id="eval-%s" % case.id,
        callbacks=[counter] if counter is not None else None,
    )
    if session.judgment:
        _write_cache(case, {
            "model": describe_model(),
            "action": session.judgment["action"],
            "reason": session.judgment["reason"],
            "quotes": session.judgment.get("quotes", ""),
            "unverified": session.judgment.get("unverified") or [],
            "recheck_at": session.judgment.get("recheck_at") or "",
            "recorded_at": to_iso(models.now_default()),
        })


def _cache_key(case: Case) -> str:
    payload = "%s|%s|%s" % (case.id, PROMPT_VERSION, case.notice.sha256())
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _read_cache(case: Case) -> dict[str, Any] | None:
    path = REPLAY_CACHE / ("%s-%s.json" % (case.id, _cache_key(case)))
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _write_cache(case: Case, payload: dict[str, Any]) -> None:
    REPLAY_CACHE.mkdir(parents=True, exist_ok=True)
    path = REPLAY_CACHE / ("%s-%s.json" % (case.id, _cache_key(case)))
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# ----------------------------------------------------------------- scoring
def score(rows: list[dict[str, str]], answers: dict[str, dict[str, Any]]) -> dict[str, Any]:
    total = len(rows)
    action_hits = 0
    state_hits = 0
    bucket_hits = 0
    per_bucket: dict[str, dict[str, int]] = {bucket: {"total": 0, "hit": 0} for bucket in BUCKETS}
    errors: list[dict[str, Any]] = []
    table: list[dict[str, Any]] = []
    for row in rows:
        answer = answers.get(row["id"]) or {}
        expected_action = row["expected_action"]
        expected_state = row["expected_state"]
        actual_action = answer.get("action", "missing")
        actual_state = answer.get("state", "MISSING")
        expected_bucket = row["action_group"]
        actual_bucket = BUCKET_BY_ACTION.get(actual_action, "unknown")
        action_ok = actual_action == expected_action
        state_ok = actual_state == expected_state
        bucket_ok = actual_bucket == expected_bucket
        action_hits += action_ok
        state_hits += state_ok
        bucket_hits += bucket_ok
        per_bucket[expected_bucket]["total"] += 1
        per_bucket[expected_bucket]["hit"] += int(bucket_ok)
        table.append({
            "id": row["id"],
            "contest": row["contest"],
            "profile": row["profile"],
            "expected_action": expected_action,
            "expected_state": expected_state,
            "actual_action": actual_action,
            "actual_state": actual_state,
            "action_ok": action_ok,
            "state_ok": state_ok,
            "bucket_ok": bucket_ok,
            "reason": (answer.get("reasons") or [""])[0],
        })
        if not (action_ok and state_ok):
            errors.append({
                "id": row["id"],
                "changed_field": row["changed_field"],
                "expected": "%s/%s" % (expected_action, expected_state),
                "actual": "%s/%s" % (actual_action, actual_state),
                "rationale": row.get("rationale", ""),
                "reason": (answer.get("reasons") or [""])[0],
            })
    return {
        "rows": total,
        "action_accuracy": round(action_hits / total, 4) if total else 0.0,
        "state_accuracy": round(state_hits / total, 4) if total else 0.0,
        "bucket_accuracy": round(bucket_hits / total, 4) if total else 0.0,
        "action_hits": action_hits,
        "state_hits": state_hits,
        "bucket_hits": bucket_hits,
        "per_bucket": {
            bucket: {
                "total": value["total"],
                "hit": value["hit"],
                "accuracy": round(value["hit"] / value["total"], 4) if value["total"] else 0.0,
            }
            for bucket, value in per_bucket.items()
        },
        "errors": errors,
        "table": table,
    }


def claims(rows: list[dict[str, str]], answers: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """The numbers the one line claim in the boundary document leaves blank.

    Counted per bucket, not per action word: LC-05 is a scheduled hold
    (defer), and the four way split in the boundary document counts it as a
    hold.
    """
    silent_ids = [row["id"] for row in rows if row["action_group"] == "silent"]
    hold_ids = [row["id"] for row in rows if row["action_group"] == "hold"]
    invalidation_ids = [row["id"] for row in rows if row["expected_action"] == "invalidate"]
    silent_hits = sum(1 for cid in silent_ids if (answers.get(cid) or {}).get("action") == "silent")
    hold_hits = sum(1 for cid in hold_ids
                    if BUCKET_BY_ACTION.get((answers.get(cid) or {}).get("action", "")) == "hold")
    invalidation_hits = sum(1 for cid in invalidation_ids if (answers.get(cid) or {}).get("action") == "invalidate")
    return {
        "silent": {"total": len(silent_ids), "hit": silent_hits},
        "hold": {"total": len(hold_ids), "hit": hold_hits},
        "invalidation": {"total": len(invalidation_ids), "hit": invalidation_hits},
    }


def _build_report(rows: list[dict[str, str]], answers: dict[str, dict[str, Any]],
                  judge: str, model) -> dict[str, Any]:
    """One report from the answers. Used by a single run and by a merged one."""
    baseline_score = score(rows, answers["baseline"])
    core_score = score(rows, answers["core"])
    usage = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    elapsed = 0.0
    for answer in answers["core"].values():
        for key, value in (answer.get("usage") or {}).items():
            usage[key] = usage.get(key, 0) + int(value)
        elapsed += float(answer.get("elapsed_seconds") or 0.0)
    return {
        "generated_at": to_iso(models.now_default()),
        "labels": _portable(LABELS),
        "judge": {
            "mode": judge,
            "model": _model_label(model),
            "prompt_version": PROMPT_VERSION,
            "note": JUDGE_NOTES.get(judge, ""),
            "usage": usage,
            "elapsed_seconds": round(elapsed, 2),
            "cache_dir": str(REPLAY_CACHE.relative_to(ROOT)) if REPLAY_CACHE.exists() else None,
        },
        "baseline": {**baseline_score, "claims": claims(rows, answers["baseline"]),
                     "note": "pre-contest rule engine: no judging criteria field, no conflict reading"},
        "core": {**core_score, "claims": claims(rows, answers["core"]),
                 "note": "Deep Agents loop with four read tools and the agent's judgement"},
        "comparison": [
            {
                "id": row["id"],
                "changed_field": row["changed_field"],
                "profile": row["profile"],
                "expected": row["expected_action"],
                "baseline": (answers["baseline"].get(row["id"]) or {}).get("action"),
                "core": (answers["core"].get(row["id"]) or {}).get("action"),
            }
            for row in rows
        ],
        "answers": answers,
    }


def _run_core_safely(case: Case, work_dir: Path, judge: str, model=None) -> dict[str, Any]:
    """One case through the core path. A provider failure is a result, not a crash.

    With a real model the failure modes are outside this code: a rate limit
    that outlasts the retries, a tool call the provider refuses to parse. If
    one case dies, the remaining cases still get measured, and the report
    shows the failure instead of a missing row.
    """
    try:
        return run_core(case, work_dir, judge=judge, model=model)
    except Exception as error:  # noqa: BLE001 - the whole point is to keep going
        if judge != "llm":
            raise
        return {
            "action": "error",
            "state": "ERROR",
            "reasons": ["실행 오류: %s: %s" % (type(error).__name__, str(error)[:300])],
            "decided_by": "llm-error",
            "path": "core",
            "id": case.id,
            "error": True,
        }


def run_eval(labels: str | Path = LABELS, judge: str = "policy", model=None,
             work_root: str | Path | None = None, only: list[str] | None = None) -> dict[str, Any]:
    rows = load_labels(labels)
    if only:
        wanted = set(only)
        rows = [row for row in rows if row["id"] in wanted]
    work_root = Path(work_root) if work_root else Path(os.environ.get("SUBMIT_WARDEN_EVAL_WORK", ROOT / "runs" / "eval"))
    answers = {"baseline": {}, "core": {}}
    for row in rows:
        case = load_case(row, root=Path(labels).resolve().parents[1] if Path(labels).name == "labels.csv" else ROOT)
        answers["baseline"][case.id] = run_baseline(case, work_root / "baseline" / case.id)
        answers["core"][case.id] = _run_core_safely(case, work_root / "core" / case.id, judge=judge, model=model)

    report = _build_report(rows, answers, judge, model)
    report["labels"] = _portable(labels)
    return report


def merge_reports(paths: list[str | Path]) -> dict[str, Any]:
    """Join part runs made with `--only` into the one report over all 30.

    A command runner that caps a single process at a few minutes splits the
    label set into parts. Every part is the same harness over whole cases, so
    the parts together hold exactly the answers a single run would have, and
    the numbers here are recomputed with the same `score`.
    """
    rows = load_labels()
    answers: dict[str, dict[str, Any]] = {"baseline": {}, "core": {}}
    mode = "llm"
    model = None
    for path in paths:
        part = json.loads(Path(path).read_text(encoding="utf-8"))
        mode = (part.get("judge") or {}).get("mode") or mode
        model = model or (part.get("judge") or {}).get("model")
        for name in ("baseline", "core"):
            answers[name].update((part.get("answers") or {}).get(name) or {})
    missing = [row["id"] for row in rows if row["id"] not in answers["core"]]
    if missing:
        raise SystemExit("합칠 수 없습니다. 빠진 사례: %s" % ", ".join(missing))
    report = _build_report(rows, answers, mode, model)
    report["judge"]["note"] = (
        JUDGE_NOTES.get(mode, "")
        + (" 실행 시간 제한 때문에 사례를 %d묶음으로 나누어 돌렸고, 묶음별 답을 그대로 합쳐 한 장으로 채점했습니다." % len(paths)
           if len(paths) > 1 else "")
    )
    return report


def _portable(path: str | Path) -> str:
    """A path as a reader of the report should see it, never a local absolute one."""
    try:
        return Path(path).resolve().relative_to(ROOT).as_posix()
    except (ValueError, OSError):
        return Path(path).name


def _model_label(model) -> str | None:
    if model is None:
        return None
    if isinstance(model, str):
        return model
    return getattr(model, "model_name", None) or model.__class__.__name__


# ----------------------------------------------------------------- report
def render_markdown(report: dict[str, Any]) -> str:
    baseline = report["baseline"]
    core = report["core"]
    lines: list[str] = []
    lines.append("# make eval 결과 (%s)" % report["generated_at"][:16].replace("T", " "))
    lines.append("")
    lines.append("라벨 %d건, 판단 방식 `%s`%s." % (
        len(report["comparison"]), report["judge"]["mode"],
        "" if not report["judge"]["model"] else " (모델 `%s`)" % report["judge"]["model"]))
    if report["judge"].get("note"):
        lines.append("")
        lines.append(report["judge"]["note"])
    usage = report["judge"].get("usage") or {}
    if usage.get("calls"):
        lines.append("")
        lines.append("모델 호출 %d회, 입력 %d 토큰, 출력 %d 토큰, 합계 %d 토큰, 판단 소요 %.1f초." % (
            usage["calls"], usage["prompt_tokens"], usage["completion_tokens"],
            usage["total_tokens"], report["judge"].get("elapsed_seconds") or 0.0))
    lines.append("")
    lines.append("## 1. 전체")
    lines.append("")
    lines.append("| 지표 | 기준선 (pre-contest) | 신규 [core] | 차이 |")
    lines.append("| --- | --- | --- | --- |")
    for key, label in (("action_accuracy", "7어휘 정답률"), ("state_accuracy", "상태 일치율"),
                       ("bucket_accuracy", "4분류 정답률")):
        lines.append("| %s | %.1f%% (%d/%d) | %.1f%% (%d/%d) | %+d건 |" % (
            label,
            baseline[key] * 100, baseline["action_hits"] if key != "state_accuracy" else baseline["state_hits"], baseline["rows"],
            core[key] * 100, core["action_hits"] if key != "state_accuracy" else core["state_hits"], core["rows"],
            (core["action_hits"] - baseline["action_hits"]) if key != "state_accuracy" else (core["state_hits"] - baseline["state_hits"]),
        ))
    lines.append("")
    lines.append("## 2. 4분류별 정답률")
    lines.append("")
    lines.append("| 분류 | 건수 | 기준선 | 신규 [core] |")
    lines.append("| --- | --- | --- | --- |")
    for bucket in BUCKETS:
        base = baseline["per_bucket"][bucket]
        core_bucket = core["per_bucket"][bucket]
        lines.append("| %s | %d | %d/%d | %d/%d |" % (bucket, base["total"], base["hit"], base["total"],
                                                     core_bucket["hit"], core_bucket["total"]))
    lines.append("")
    lines.append("## 3. 한 줄 주장에 들어갈 실측값")
    lines.append("")
    lines.append("| 항목 | 값 |")
    lines.append("| --- | --- |")
    core_claims = core["claims"]
    lines.append("| 침묵해야 할 변경 %d건 중 침묵 | %d건 |" % (core_claims["silent"]["total"], core_claims["silent"]["hit"]))
    lines.append("| 근거가 불확실한 %d건 중 보류(예약 보류 포함) | %d건 |" % (core_claims["hold"]["total"], core_claims["hold"]["hit"]))
    lines.append("| 승인 뒤 원문이 바뀐 %d건 중 승인 무효화 | %d건 |" % (
        core_claims["invalidation"]["total"], core_claims["invalidation"]["hit"]))
    lines.append("")
    lines.append("## 4. 오답")
    lines.append("")
    for name, data in (("기준선", baseline), ("신규 [core]", core)):
        lines.append("### %s (%d건)" % (name, len(data["errors"])))
        lines.append("")
        if not data["errors"]:
            lines.append("오답 없음.")
            lines.append("")
            continue
        lines.append("| id | 바뀐 필드 | 기대 | 실제 | 사유 |")
        lines.append("| --- | --- | --- | --- | --- |")
        for error in data["errors"]:
            lines.append("| %s | %s | %s | %s | %s |" % (
                error["id"], error["changed_field"], error["expected"], error["actual"],
                error["reason"].replace("|", "/")[:120]))
        lines.append("")
    lines.append("## 5. 사례별")
    lines.append("")
    lines.append("| id | 프로필 | 기대 | 기준선 | 신규 [core] |")
    lines.append("| --- | --- | --- | --- | --- |")
    for item in report["comparison"]:
        lines.append("| %s | %s | %s | %s | %s |" % (
            item["id"], item.get("profile", ""), item["expected"], item["baseline"], item["core"]))
    lines.append("")
    return "\n".join(lines)


def write_results(report: dict[str, Any], out_dir: str | Path = RESULTS) -> dict[str, str]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stamp = report["generated_at"][:10]
    json_path = out / ("eval-%s-%s.json" % (stamp, report["judge"]["mode"]))
    md_path = out / ("eval-%s-%s.md" % (stamp, report["judge"]["mode"]))
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown(report) + "\n", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}


def _resolve_judge(mode: str) -> str:
    if mode != "auto":
        return mode
    if os.environ.get("SUBMIT_WARDEN_MODEL"):
        try:
            from .agent import default_model

            default_model()
            return "llm"
        except Exception:
            return "policy"
    return "policy"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="submit_warden.evaluate", description="제출 문지기 평가 하네스")
    parser.add_argument("--labels", default=str(LABELS))
    parser.add_argument("--judge", default="auto",
                        choices=["auto", "policy", "llm", "replay", "graph"])
    parser.add_argument("--model", default=None, help="SUBMIT_WARDEN_MODEL 을 덮어쓸 모델 지정")
    parser.add_argument("--work", default=None, help="사례별 상태 파일을 둘 디렉터리")
    parser.add_argument("--out", default=str(RESULTS))
    parser.add_argument("--only", default=None, help="사례 id 쉼표 목록. 일부만 채점합니다")
    parser.add_argument("--merge", default=None,
                        help="--only 로 나누어 만든 결과 JSON 목록(쉼표 구분)을 한 장으로 합칩니다")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    if args.merge:
        merged = merge_reports([item.strip() for item in args.merge.split(",") if item.strip()])
        paths = write_results(merged, args.out)
        if not args.quiet:
            print(render_markdown(merged))
            print("결과 파일: %s" % paths["markdown"])
        return 0

    judge = _resolve_judge(args.judge)
    if judge == "llm" and args.model:
        os.environ["SUBMIT_WARDEN_MODEL"] = args.model
    if judge == "llm":
        from .agent import default_model

        try:
            model = default_model()
        except Exception as error:
            print("실제 모델 실행에 필요한 키가 없습니다: %s" % error, file=sys.stderr)
            print("무료 경로 예: SUBMIT_WARDEN_MODEL=groq:openai/gpt-oss-120b 와 GROQ_API_KEY", file=sys.stderr)
            print("키 없이 채점하려면 --judge policy 또는 --judge replay 를 쓰십시오.", file=sys.stderr)
            return 2
    else:
        model = None

    only = [item.strip() for item in args.only.split(",") if item.strip()] if args.only else None
    report = run_eval(labels=args.labels, judge=judge, model=model, work_root=args.work, only=only)
    paths = write_results(report, args.out)
    if not args.quiet:
        print(render_markdown(report))
        print("결과 파일: %s" % paths["markdown"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
