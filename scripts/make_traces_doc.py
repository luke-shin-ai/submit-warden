"""Build docs/TRACES.md from the replay output.

The competition asks for at least five execution records showing what the
agent did, what it stayed silent on, and what it refused. The replay writes
one trace per fixture, so the document is generated rather than hand written.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "runs"
TARGET = ROOT / "docs" / "TRACES.md"


def main() -> None:
    lines: list[str] = []
    lines.append("# 실행 기록")
    lines.append("")
    lines.append("아래 기록은 `python3 -m submit_warden demo`가 만든 것입니다. 각 폴더에 `summary.json`, `trace.jsonl`, `state.sqlite`가 그대로 남습니다.")
    lines.append("기록은 입력, 근거 해시, 판단, 승인 응답, 실행 결과 순서로 남습니다.")
    lines.append("")
    for summary_path in sorted(RUNS.glob("*/summary.json")):
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        trace_path = summary_path.parent / "trace.jsonl"
        digest = hashlib.sha256(trace_path.read_bytes()).hexdigest()[:16] if trace_path.exists() else "없음"
        lines.append("## %s %s" % (summary_path.parent.name, summary.get("title", "")))
        lines.append("")
        lines.append("- 최종 상태: `%s`" % summary.get("state"))
        lines.append("- 제출 차단: %s" % ("예" if summary.get("submission_blocked") else "아니오"))
        lines.append("- trace sha256 앞 16자리: `%s`" % digest)
        lines.append("")
        for step in summary.get("steps", []):
            lines.append("### %d단계 %s (%s)" % (step["index"], step["notice"], step["now"]))
            lines.append("")
            lines.append("- 판단: `%s`" % step["state"])
            for reason in step.get("reasons", []):
                lines.append("- 근거: %s" % reason)
            for action in step.get("actions", []):
                lines.append(
                    "- 승인 요청: `%s` %s (증거 %s)" % (
                        action.get("kind"), action.get("summary", ""),
                        str(action.get("evidence_sha256", ""))[:12],
                    )
                )
            for withdrawn in step.get("withdrawn", []):
                lines.append("- 철회: `%s` %s" % (withdrawn.get("action_id"), withdrawn.get("reason", "")))
            if step.get("execution"):
                execution = step["execution"]
                lines.append(
                    "- 실행: %s (%s)" % (
                        "실행함" if execution.get("executed") else "실행하지 않음",
                        execution.get("reason", ""),
                    )
                )
            for artifact in step.get("artifacts", []):
                lines.append("- 산출물: `%s`" % Path(artifact).name)
            lines.append("")
    TARGET.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("wrote", TARGET)


if __name__ == "__main__":
    main()
