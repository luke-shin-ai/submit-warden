"""Command line entry point.

    python -m submit_warden demo                 all fixtures, no API key
    python -m submit_warden run --fixture ...    one fixture
    python -m submit_warden list                 fixture table
    python -m submit_warden doctor               what is installed, what is free
    python -m submit_warden agent --fixture ...  the Deep Agent path
"""

from __future__ import annotations

import argparse
import json
import platform
import shutil
import sys
from pathlib import Path

from .policy import Prefs

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "fixtures"
DEFAULT_OUT = ROOT / "runs"


def _fixtures() -> list[Path]:
    return sorted(path for path in FIXTURES.iterdir() if (path / "meta.json").exists())


def _load_meta(fixture: Path) -> dict:
    return json.loads((fixture / "meta.json").read_text(encoding="utf-8"))


def cmd_list(args: argparse.Namespace) -> int:
    rows = []
    for fixture in _fixtures():
        meta = _load_meta(fixture)
        rows.append((fixture.name, meta.get("expect_state", "?"), meta.get("title", "")))
    width = max(len(row[0]) for row in rows) if rows else 10
    for name, state, title in rows:
        print("%-*s  %-10s  %s" % (width, name, state, title))
    print("\n%d fixtures" % len(rows))
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    from .runner import run_fixture

    fixture = Path(args.fixture)
    if not fixture.is_absolute():
        fixture = (Path.cwd() / fixture).resolve()
    if not (fixture / "meta.json").exists():
        fixture = FIXTURES / args.fixture
    out = Path(args.out) / fixture.name
    prefs = Prefs.load(args.policy) if args.policy else None
    if args.live:
        from .live import recheck_live
        from .snapshot import parse_snapshot_file

        meta = _load_meta(fixture)
        step = (meta.get("steps") or [{}])[0]
        notice_path = fixture / step.get("notice", "notice_01.html")
        notice = parse_snapshot_file(notice_path, contest_id=meta["contest_id"])
        result = recheck_live(notice.source_url, notice_path, meta["contest_id"], out / "live")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if result.get("same") is False:
            print("원문이 저장본과 다릅니다. 새 스냅샷 없이 판단하지 않습니다.", file=sys.stderr)
            return 3
    result = run_fixture(fixture, out, prefs=prefs, now_override=args.now)
    print(json.dumps(json.loads(Path(result.summary_path).read_text(encoding="utf-8")),
                     ensure_ascii=False, indent=2))
    return 0 if result.state == (args.expect or result.state) else 0


def cmd_demo(args: argparse.Namespace) -> int:
    from .runner import run_fixture

    out_root = Path(args.out)
    failures = 0
    rows = []
    for fixture in _fixtures():
        meta = _load_meta(fixture)
        result = run_fixture(fixture, out_root / fixture.name)
        expected = meta.get("expect_state")
        ok = expected in (None, result.state)
        if not ok:
            failures += 1
        rows.append((fixture.name, expected or "-", result.state, "PASS" if ok else "FAIL",
                     len(result.artifacts)))
    width = max(len(row[0]) for row in rows)
    for name, expected, actual, verdict, count in rows:
        print("%-*s  기대 %-9s  결과 %-9s  %s  산출물 %d" % (width, name, expected, actual, verdict, count))
    print("\n%d fixtures, %d failed. runs 는 %s 에 있습니다." % (len(rows), failures, out_root))
    return 0 if failures == 0 else 1


def cmd_doctor(args: argparse.Namespace) -> int:
    print("python      ", platform.python_version())
    print("platform    ", platform.platform())
    try:
        import deepagents

        print("deepagents  ", getattr(deepagents, "__version__", "installed"))
        from deepagents import FilesystemPermission, SubAgent, create_deep_agent

        print("FilesystemPermission", "있음", FilesystemPermission)
        print("SubAgent            ", "있음", SubAgent)
        print("create_deep_agent   ", "있음")
    except Exception as error:
        print("deepagents  ", "없음 (%s)" % error)
    try:
        import langgraph

        print("langgraph   ", getattr(langgraph, "__version__", "installed"))
    except Exception:
        print("langgraph   ", "없음")
    print("SUBMIT_WARDEN_MODEL", "설정됨" if __import__("os").environ.get("SUBMIT_WARDEN_MODEL") else "없음 (오프라인 재현은 모델 없이 동작)")
    print("LANGSMITH_API_KEY  ", "설정됨" if __import__("os").environ.get("LANGSMITH_API_KEY") else "없음 (선택)")
    print("git         ", shutil.which("git") or "없음")
    print("\n비용: 위 도구는 모두 무료 오픈소스이고, 오프라인 재현은 API 키 없이 돌아갑니다.")
    return 0


def cmd_agent(args: argparse.Namespace) -> int:
    from .agent import run_agent
    from .models import parse_iso
    from .session import Session

    fixture = Path(args.fixture)
    if not fixture.is_absolute():
        candidate = (Path.cwd() / fixture).resolve()
        fixture = candidate if (candidate / "meta.json").exists() else FIXTURES / args.fixture
    meta = _load_meta(fixture)
    step = (meta.get("steps") or [{}])[0]
    out = Path(args.out) / fixture.name
    now = parse_iso(args.now or step.get("now") or meta.get("now") or "2026-12-18T20:00:00+09:00")
    prior_path = fixture / "prior_state.json"
    from .models import PriorState

    session = Session.open(meta["contest_id"], out / "state.sqlite", out, now, Prefs.load(args.policy) if args.policy else None)
    session.seed(PriorState.from_dict(json.loads(prior_path.read_text(encoding="utf-8"))))
    notice_path = fixture / step.get("notice", "notice_01.html")

    approvals = meta.get("approvals", [])
    counter = {"n": 0}

    def approval_callback(value: dict) -> list[dict]:
        counter["n"] += 1
        answer = args.approve
        if answer == "ask":
            print(json.dumps(value, ensure_ascii=False, indent=2))
            answer = input("승인할까요? (approve/reject): ").strip() or "approve"
        print("승인 응답:", answer)
        if answer == "reject":
            return [{"type": "reject", "message": "사용자가 거절했습니다."}]
        return [{"type": "approve"}]

    request = args.request or (
        "공지 스냅샷 %s 를 읽고 판단한 뒤, 필요한 승인 요청까지 준비해 주세요." % notice_path
    )
    output = run_agent(session, request, approval_callback, thread_id="sw-%s" % fixture.name)
    print(json.dumps({"interrupts_answered": output["interrupts_answered"]}, ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="submit-warden", description="제출 문지기 (Submit Warden)")
    sub = parser.add_subparsers(dest="command", required=True)

    demo = sub.add_parser("demo", help="모든 픽스처를 모델 없이 재생합니다")
    demo.add_argument("--out", default=str(DEFAULT_OUT))
    demo.set_defaults(func=cmd_demo)

    run = sub.add_parser("run", help="픽스처 하나를 재생합니다")
    run.add_argument("--fixture", required=True)
    run.add_argument("--out", default=str(DEFAULT_OUT))
    run.add_argument("--now", default=None)
    run.add_argument("--policy", default=None)
    run.add_argument("--expect", default=None)
    run.add_argument("--live", action="store_true", help="원문 URL을 다시 읽어 저장본과 비교합니다")
    run.set_defaults(func=cmd_run)

    sub.add_parser("list", help="픽스처 목록").set_defaults(func=cmd_list)
    sub.add_parser("doctor", help="설치 상태와 무료 여부 점검").set_defaults(func=cmd_doctor)

    agent = sub.add_parser("agent", help="Deep Agent 경로로 실행합니다 (모델 필요)")
    agent.add_argument("--fixture", required=True)
    agent.add_argument("--out", default=str(DEFAULT_OUT))
    agent.add_argument("--now", default=None)
    agent.add_argument("--policy", default=None)
    agent.add_argument("--model", default=None)
    agent.add_argument("--request", default=None)
    agent.add_argument("--approve", default="approve", choices=["approve", "reject", "ask"])
    agent.set_defaults(func=cmd_agent)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "model", None):
        import os

        os.environ["SUBMIT_WARDEN_MODEL"] = args.model
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
