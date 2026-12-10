"""One live run: real page, free reader model, deterministic decision, record.

This is deliberately separate from `runner.py`. The ten fixtures in `runs/`
must keep reproducing byte for byte with no API key, so nothing here touches
that path. A live run writes under `runs/live/<fixture>/` and records what the
network actually returned, what the model actually read, and what the
deterministic layer did with it.

Order of a run:

    fetch      one read only GET of the source URL
    parse      the site adapter reads the page's own markup
    compare    the saved snapshot fields are lined up with the page
    reader     the reader role reads the same page and reports JSON
    crosscheck the two readings and the snapshot are compared in Python
    decide     the state machine decides (HELD when the readings disagree)
    approve    the approval gate is answered, artifacts are written

Nothing is sent, paid or posted. The only outbound call is the GET.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from . import models
from .agent import describe_model, run_agent
from .bizinfo import BizinfoParseError, compare_with_snapshot, content_excerpt, is_bizinfo_url, parse_bizinfo
from .live import USER_AGENT, fetch
from .models import PriorState, parse_iso, to_iso
from .policy import Prefs
from .reader import _first_json_object, compare_readings, extract_with_model, validate_reading
from .core import CoreSession
from .snapshot import parse_snapshot_file, parse_snapshot_text

LIVE_ROOT = "runs/live"


class LiveRunError(RuntimeError):
    pass


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


class Trace:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")
        self.seq = 0

    def write(self, ts: str, event: str, payload: dict) -> None:
        self.seq += 1
        record = {"seq": self.seq, "ts": ts, "event": event, "payload": payload}
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def _messages_summary(messages: list) -> tuple[list[dict], dict | None]:
    """Tool calls, and the reader subagent's JSON when it produced one."""
    calls: list[dict] = []
    reader_reading: dict | None = None
    pending_subagent: str | None = None
    for message in messages:
        kind = type(message).__name__
        tool_calls = getattr(message, "tool_calls", None) or []
        for call in tool_calls:
            name = call.get("name")
            args = call.get("args") or {}
            calls.append({"tool": name, "args": args})
            if name == "task":
                pending_subagent = str(args.get("subagent_type", ""))
        if kind == "ToolMessage":
            name = getattr(message, "name", "")
            content = message.content if isinstance(message.content, str) else json.dumps(message.content, ensure_ascii=False)
            if name == "task" and pending_subagent == "reader" and reader_reading is None:
                raw = _first_json_object(content)
                if raw is not None:
                    reader_reading = raw
            pending_subagent = None
    return calls, reader_reading


def _final_message(messages: list) -> str:
    for message in reversed(messages):
        if type(message).__name__ == "AIMessage" and isinstance(message.content, str) and message.content.strip():
            return message.content.strip()
    return ""


def _url_label(url: str) -> str:
    """A folder name a person can read, never a query string."""
    match = re.search(r"pblancId=([A-Za-z0-9_]+)", url or "")
    if match:
        return match.group(1)
    tail = (url or "live").rstrip("/").split("/")[-1].split("?")[0]
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", tail) or "live"


def run_live(
    out_root: str | Path,
    fixture: str | Path | None = None,
    url: str | None = None,
    model=None,
    now: str | None = None,
    use_agent: bool = True,
    approve: bool = True,
) -> dict:
    fixture_dir = Path(fixture).resolve() if fixture else None
    meta: dict = {}
    if fixture_dir is not None:
        meta = json.loads((fixture_dir / "meta.json").read_text(encoding="utf-8"))
    contest_id = meta.get("contest_id") or "live"
    fetched_at = to_iso(datetime.now(models.KST))
    # The judgement runs at the moment the event arrived, which is the fixture's
    # own step time, not the wall clock of the fetch. Fetching the page later
    # should not move the deadline logic.
    judged_at = now or (meta.get("steps") or [{}])[0].get("now") or fetched_at
    moment = parse_iso(judged_at)

    snapshot_notice = None
    if fixture_dir is not None:
        step = (meta.get("steps") or [{}])[0]
        snapshot_path = fixture_dir / step.get("notice", "notice_01.html")
        snapshot_notice = parse_snapshot_file(snapshot_path, contest_id=contest_id)
        source_url = url or snapshot_notice.source_url
    else:
        snapshot_path = None
        source_url = url or ""

    label = fixture_dir.name if fixture_dir else _url_label(source_url)
    out = Path(out_root) / label
    out.mkdir(parents=True, exist_ok=True)
    trace = Trace(out / "trace.jsonl")

    if not source_url:
        raise LiveRunError("원문 주소가 없습니다. --url 로 지정하세요.")

    trace.write(fetched_at, "fetch_started", {"url": source_url, "user_agent": USER_AGENT})
    try:
        html, live_sha = fetch(source_url)
    except Exception as error:
        trace.write(fetched_at, "fetch_failed", {"error": str(error)})
        raise LiveRunError("원문을 읽지 못했습니다: %s" % error) from error

    # The full page is mostly site chrome. For a 기업마당 notice the record
    # keeps the block the parser read, and fetch.json keeps the text hash of
    # the whole page so anyone can re-fetch and compare.
    excerpt = is_bizinfo_url(source_url)
    raw_path = out / (("page-%s.excerpt.html" if excerpt else "live-%s.html") % live_sha[:12])
    raw_path.write_text(content_excerpt(html) if excerpt else html, encoding="utf-8")
    _write_json(out / "fetch.json", {
        "url": source_url,
        "fetched_at": fetched_at,
        "text_sha256": live_sha,
        "stored_html": raw_path.name,
        "stored_note": "본문 구역 발췌" if excerpt else "받은 그대로",
        "bytes": len(html.encode("utf-8")),
        "user_agent": USER_AGENT,
        "method": "GET (read only)",
    })
    trace.write(fetched_at, "fetch_done", {"text_sha256": live_sha, "bytes": len(html.encode("utf-8"))})

    adapter = "snapshot-markers"
    parsed = None
    try:
        marker_notice = parse_snapshot_text(html, contest_id=contest_id)
    except Exception:
        marker_notice = None
    if marker_notice is not None:
        live_notice = marker_notice
    elif is_bizinfo_url(source_url):
        adapter = "bizinfo"
        try:
            parsed = parse_bizinfo(html, url=source_url)
        except BizinfoParseError as error:
            trace.write(fetched_at, "parse_failed", {"error": str(error)})
            raise LiveRunError("원문 구조를 읽지 못했습니다: %s" % error) from error
        _write_json(out / "live-fields.json", parsed.to_dict())
        try:
            live_notice = parsed.to_notice(contest_id, retrieved_at=fetched_at)
        except BizinfoParseError as error:
            trace.write(fetched_at, "deadline_missing", {"period_text": parsed.period_text})
            raise LiveRunError("원문에서 마감일을 확정하지 못했습니다: %s" % parsed.period_text) from error
    else:
        trace.write(fetched_at, "parse_failed", {"error": "알 수 없는 페이지 구조"})
        raise LiveRunError("이 페이지를 읽을 어댑터가 없습니다. 스냅샷 표식도 기업마당 구조도 아닙니다.")

    prior = None
    if fixture_dir is not None and (fixture_dir / "prior_state.json").exists():
        prior = PriorState.from_dict(json.loads((fixture_dir / "prior_state.json").read_text(encoding="utf-8")))
    required_fields_source = "page"
    if parsed is not None and not parsed.documents and prior is not None and prior.required_fields:
        # The page carries no 제출서류 list; that list lives in the attached
        # 공고문 PDF. Emptying it would read as "the required documents were
        # removed", which the page never said.
        live_notice.required_fields = list(prior.required_fields)
        required_fields_source = "prior state (페이지에 제출서류 목록이 없고 첨부 공고문 안에 있음)"

    model_name = describe_model() if model is not None else "(모델 없음)"
    reader_reading: dict = {}
    reader_source = "(읽지 못함)"
    if model is not None and parsed is not None:
        # The reader reads the page text before the decision. Its reading is
        # what the cross check compares, so it comes first.
        reader_reading = extract_with_model(model, parsed.plain_text(), moment.year)
        reader_source = "reader role (direct call, same prompt as the subagent)"
        _write_json(out / "reader-direct.json", reader_reading)
    if parsed is not None and not parsed.documents and reader_reading.get("required_fields"):
        added = []
        for name in reader_reading["required_fields"]:
            if any(name in existing or existing in name for existing in live_notice.required_fields):
                continue
            live_notice.required_fields.append(name)
            added.append(name)
        if added:
            required_fields_source = "prior state + reader (페이지 목록 없음, 리더가 본문에서 읽은 추가 서류)"

    _write_json(out / "live-notice.json", live_notice.to_dict())
    reader_target = raw_path
    if parsed is not None:
        reader_target = out / "reader-input.txt"
        reader_target.write_text(parsed.plain_text(), encoding="utf-8")
    trace.write(judged_at, "parsed", {"adapter": adapter, "deadline": live_notice.deadline,
                                      "eligibility_count": len(live_notice.eligibility),
                                      "required_field_count": len(live_notice.required_fields)})

    comparison = compare_with_snapshot(parsed, snapshot_notice) if parsed and snapshot_notice else None
    if comparison:
        _write_json(out / "comparison.json", comparison)
        trace.write(judged_at, "compared", {"same": comparison["same"],
                                            "fields": {key: value["verdict"] for key, value in comparison["fields"].items()}})

    if prior is None:
        prior = PriorState(
            contest_id=contest_id, name=live_notice.title, deadline=live_notice.deadline,
            eligibility=[], required_fields=[], submission_status="draft", locked_sha=None,
            body="", last_notice_sha256=None,
        )

    # One state file per live run, so an earlier run never leaks into this one.
    db_path = out / "state.sqlite"
    for stale in (db_path, db_path.with_name(db_path.name + "-wal"), db_path.with_name(db_path.name + "-shm")):
        if stale.exists():
            stale.unlink()
    prefs = Prefs.load(fixture_dir / "policy.json") if fixture_dir and (fixture_dir / "policy.json").exists() else Prefs()
    session = CoreSession.open(contest_id, db_path, out, moment, prefs)
    session.seed(prior)
    # The fetched notice is one file on disk; the read tool is pointed at it.
    session.register_source("live-notice.json", out / "live-notice.json")

    model_name = describe_model() if model is not None else "(모델 없음)"
    agent_record: dict = {"attempted": bool(use_agent and model is not None)}

    if use_agent and model is not None:
        request = (
            "대회 %s 의 공지 원문을 read_notice 로 읽고, read_prior_state 와 read_submission_status 로 사실을 확인한 뒤 "
            "record_judgment 로 판단을 남기세요. act 이면 propose_action 까지 준비합니다. 판단 파일은 파서가 만든 스냅샷입니다."
            % contest_id
        )
        try:
            outcome = run_agent(session, request, lambda value: [{"type": "approve"}] if approve else [{"type": "reject"}],
                                model=model, thread_id="live-%s" % label)
            messages = outcome["result"].get("messages", []) if isinstance(outcome["result"], dict) else []
            calls, subagent_reading = _messages_summary(messages)
            agent_record.update({
                "ok": True,
                "interrupts_answered": outcome["interrupts_answered"],
                "tool_calls": calls,
                "final_message": _final_message(messages),
            })
            if subagent_reading is not None:
                validated = validate_reading(subagent_reading, moment.year)
                agent_record["reader_subagent"] = validated
                if validated.get("deadline") or validated.get("title"):
                    reader_reading = validated
                    reader_source = "reader subagent (deepagents task)"
                    _write_json(out / "reader.json", validated)
        except Exception as error:  # provider error, recursion limit, tool error
            agent_record.update({"ok": False, "error": "%s: %s" % (type(error).__name__, error)})
            trace.write(judged_at, "agent_failed", {"error": agent_record["error"]})

    if not reader_reading and model is not None:
        # The agent path did not produce a reading (provider limit, weak model).
        # The same prompt is called once directly so the record still shows what
        # the reader role read, and the record says which path it came from.
        reading = extract_with_model(model, parsed.plain_text() if parsed else live_notice.body, moment.year)
        _write_json(out / "reader-direct.json", reading)
        reader_reading = reading
        reader_source = "reader role (direct call, same prompt as the subagent)"
    trace.write(judged_at, "reader_call", {"ok": reader_reading.get("ok"), "deadline": reader_reading.get("deadline"),
                                           "attempts": reader_reading.get("attempts"), "source": reader_source})

    _write_json(out / "reader.json", {**reader_reading, "model": model_name, "source": reader_source})

    crosscheck = compare_readings(
        reader_reading if reader_reading.get("ok", True) else {},
        live_notice.deadline,
        live_notice.title,
        live_notice.eligibility,
        snapshot_deadline=snapshot_notice.deadline if snapshot_notice else "",
        snapshot_eligibility=snapshot_notice.eligibility if snapshot_notice else [],
    )
    _write_json(out / "crosscheck.json", crosscheck)
    trace.write(judged_at, "crosscheck", crosscheck)

    # If the model path did not reach a decision, the deterministic layer still
    # gets the same reading and decides; the record says which path produced it.
    if session.decision is None:
        session.read_notice(contest_id, "live-notice.json")
        judgment = session.policy_judgment()
        session.record_judgment(judgment["action"], judgment["reason"], recheck_at=judgment.get("recheck_at") or "",
                                decided_by="policy-live")
        session.apply_judgment()
        if approve and session.decision.action == "act":
            session.propose_action(judgment.get("kind") or "prepare_submission",
                                   judgment.get("summary") or "바뀐 요건으로 점검표를 다시 만듭니다.",
                                   session.evidence_hash)
        agent_record["ok"] = agent_record.get("ok", False)
        agent_record["fallback"] = "결정론 경로로 마감했습니다."

    artifacts = sorted(str(path.relative_to(out)) for path in (out / "artifacts").rglob("*") if path.is_file()) \
        if (out / "artifacts").exists() else []
    actions = [
        {"action_id": row["action_id"], "kind": row["kind"], "status": row["status"],
         "evidence_sha256": row["evidence_sha256"]}
        for row in session.store.conn.execute(
            "SELECT action_id, kind, status, evidence_sha256 FROM actions WHERE contest_id = ? ORDER BY created_at",
            (session.prior.contest_id if session.prior else contest_id,),
        ).fetchall()
    ]
    summary = {
        "fixture": label,
        "url": source_url,
        "fetched_at": fetched_at,
        "judged_at": judged_at,
        "adapter": adapter,
        "model": model_name,
        "required_fields_source": required_fields_source,
        "reader_source": reader_source,
        "reader_deadline": reader_reading.get("deadline"),
        "parser_deadline": live_notice.deadline[:10],
        "snapshot_deadline": (snapshot_notice.deadline[:10] if snapshot_notice else None),
        "crosscheck": crosscheck["deadline"]["agreement"],
        "comparison_same": comparison["same"] if comparison else None,
        "state": session.decision.state if session.decision else "NO_DECISION",
        "reasons": session.decision.reasons if session.decision else [],
        "evidence_sha256": session.evidence_hash,
        "actions": actions,
        "artifacts_dir": str((out / "artifacts")) if artifacts else "",
        "artifacts": artifacts,
        "agent": agent_record,
        "note": "라이브 실행 기록입니다. runs/<fixture> 의 10개 결정론 재현과 분리되어 있습니다.",
    }
    _write_json(out / "summary.json", summary)
    trace.write(judged_at, "run_finished", {"state": summary["state"], "artifacts": artifacts,
                                             "reader": summary["reader_deadline"],
                                             "parser": summary["parser_deadline"]})
    return summary
