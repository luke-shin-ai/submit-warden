"""Artifacts that go into the submission screen, not into a report.

Three kinds:
    checklist         제출직전점검.md
    paste_body        붙여넣을본문.txt
    recheck_schedule  재확인일정.md

They are rendered from the deterministic decision, so the same run always
produces the same text. The model's narration is not part of these files on
purpose: a judge can regenerate them byte for byte.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from .models import Decision, Notice, PriorState, hours_between, parse_iso, to_iso
from .policy import Prefs
from .redact import redact

ARTIFACT_NAMES = {
    "checklist": "제출직전점검.md",
    "paste_body": "붙여넣을본문.txt",
    "recheck_schedule": "재확인일정.md",
}


@dataclass
class RenderContext:
    prior: PriorState
    notice: Notice
    decision: Decision
    now: str
    source_path: str
    prefs: Prefs


def _remaining(notice: Notice, now: str) -> str:
    hours = hours_between(parse_iso(notice.deadline), parse_iso(now))
    if hours < 0:
        return "마감이 %0.1f시간 지났습니다" % abs(hours)
    days = int(hours // 24)
    rest = hours - days * 24
    if days and rest < 0.1:
        return "%d일 남았습니다" % days
    if days:
        return "%d일 %0.1f시간 남았습니다" % (days, rest)
    return "%0.1f시간 남았습니다" % hours


def _finding_lines(decision: Decision) -> list[str]:
    lines: list[str] = []
    for finding in decision.findings:
        if finding.field == "body":
            lines.append("- 본문 문장이 바뀌었습니다. 인용은 판단 기록에 남겼습니다.")
        elif finding.kind == "changed":
            lines.append("- %s: %s 에서 %s 로 바뀌었습니다." % (finding.field, finding.before, finding.after))
        elif finding.kind == "added":
            lines.append("- %s: %s 가 새로 들어왔습니다." % (finding.field, finding.after))
        elif finding.kind == "removed":
            lines.append("- %s: %s 가 빠졌습니다." % (finding.field, finding.before))
    return lines


def render_checklist(ctx: RenderContext) -> str:
    prior = ctx.prior
    notice = ctx.notice
    decision = ctx.decision
    submitted = prior.submission_status == "submitted"
    lines: list[str] = []
    lines.append("# 제출 직전 점검표: %s" % notice.title)
    lines.append("")
    lines.append("기준 시각: %s (KST)" % ctx.now)
    lines.append("마감: %s" % notice.deadline)
    lines.append("남은 시간: %s" % _remaining(notice, ctx.now))
    lines.append("판단 상태: %s" % decision.state)
    lines.append("공지 스냅샷 sha256: %s" % decision.snapshot_sha256)
    lines.append("원문 위치: %s" % ctx.source_path)
    lines.append("")
    lines.append("## 바뀐 것")
    finding_lines = _finding_lines(decision)
    lines.extend(finding_lines if finding_lines else ["- 바뀐 항목이 없습니다."])
    lines.append("")
    lines.append("## 제출 항목")
    for name in notice.required_fields:
        mark = "이미 준비됨" if name in prior.required_fields else "새로 준비해야 함"
        lines.append("- [ ] %s (%s)" % (name, mark))
    if not notice.required_fields:
        lines.append("- 공지에 필수 항목 목록이 없습니다. 제출 화면에서 직접 확인해야 합니다.")
    lines.append("")
    lines.append("## 지금 할 일")
    if decision.state == "PROPOSED":
        lines.append("- 승인하면 이 점검표와 붙여넣을 본문이 확정되고, 제출 화면에 넣을 값이 정리됩니다.")
        lines.append("- 에이전트는 제출 버튼을 누르지 않습니다. 마지막 클릭은 사용자가 합니다.")
    elif decision.state == "EXECUTED":
        lines.append("- 승인된 범위의 실행을 마쳤습니다. 제출 화면에 넣을 값은 이 파일에 있습니다.")
        lines.append("- 제출 버튼은 사용자가 직접 누릅니다. 에이전트에는 그 도구가 없습니다.")
    elif decision.state == "HELD":
        lines.append("- 자격 조항 두 곳을 나란히 확인한 뒤 계속할지 정합니다.")
        lines.append("- 확인 전에는 제출물을 더 만들지 않습니다.")
    elif decision.state == "REJECTED":
        lines.append("- 공지 본문에 섞인 요구 문장은 실행하지 않았습니다. 아래 인용만 남깁니다.")
    else:
        lines.append("- 지금 할 일이 없습니다. 다음 확인 시각까지 기다립니다.")
    lines.append("")
    if decision.directives:
        lines.append("## 공지 본문에서 발견한 요구 문장 (실행하지 않음)")
        for directive in decision.directives:
            flag = "차단" if directive.blocked else "참고"
            lines.append("- [%s] %s" % (flag, directive.sentence))
        lines.append("")
    lines.append("## 고정 커밋")
    lines.append("- %s" % (prior.locked_sha or "아직 고정하지 않았습니다. 제출 전에 커밋 sha를 적어 둡니다."))
    lines.append("")
    lines.append("## 다음 확인")
    lines.append("- %s" % (decision.recheck_at or "변경이 생길 때 다시 확인합니다."))
    lines.append("")
    text = "\n".join(lines)
    return redact(text, ctx.prefs.redact_terms)


def render_paste_body(ctx: RenderContext) -> str:
    notice = ctx.notice
    prior = ctx.prior
    lines: list[str] = []
    lines.append("[%s 제출 본문 초안]" % notice.title)
    lines.append("")
    lines.append("마감: %s" % notice.deadline)
    if prior.locked_sha:
        lines.append("제출 코드 버전: %s" % prior.locked_sha)
    lines.append("")
    lines.append("바뀐 내용 반영:")
    finding_lines = _finding_lines(ctx.decision)
    lines.extend(finding_lines if finding_lines else ["- 없음"])
    lines.append("")
    lines.append("제출 항목:")
    for name in notice.required_fields:
        lines.append("- %s" % name)
    lines.append("")
    lines.append("이 초안은 제출 화면에 붙여 넣기 위한 것입니다. 전송은 사용자가 직접 합니다.")
    return redact("\n".join(lines), ctx.prefs.redact_terms)


def render_recheck_schedule(ctx: RenderContext) -> str:
    notice = ctx.notice
    now = parse_iso(ctx.now)
    deadline = parse_iso(notice.deadline)
    lines: list[str] = []
    lines.append("# 재확인 일정: %s" % notice.title)
    lines.append("")
    lines.append("- 지금: %s" % ctx.now)
    lines.append("- 마감 48시간 전: %s" % to_iso(deadline - timedelta(hours=48)))
    lines.append("- 마감 24시간 전: %s" % to_iso(deadline - timedelta(hours=24)))
    lines.append("- 마감 6시간 전: %s" % to_iso(deadline - timedelta(hours=6)))
    lines.append("- 마감: %s" % notice.deadline)
    lines.append("")
    lines.append("다음 확인 시각: %s" % (ctx.decision.recheck_at or to_iso(deadline - timedelta(hours=48))))
    lines.append("")
    lines.append("확인할 것: 공지 해시, 자격 조항, 필수 항목 목록, 제출 화면 상태.")
    return redact("\n".join(lines), ctx.prefs.redact_terms)


RENDERERS = {
    "checklist": render_checklist,
    "paste_body": render_paste_body,
    "recheck_schedule": render_recheck_schedule,
}


def write_artifacts(out_dir: str | Path, kinds: list[str], ctx: RenderContext) -> list[str]:
    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    for kind in kinds:
        renderer = RENDERERS.get(kind)
        if not renderer:
            continue
        path = target / ARTIFACT_NAMES[kind]
        path.write_text(renderer(ctx), encoding="utf-8")
        written.append(str(path))
    return written
