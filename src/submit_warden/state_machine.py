"""The approval invalidation machine.

One question decides every transition: does the new evidence invalidate an
existing approval? Five states answer it.

    SILENT     nothing worth interrupting for
    PROPOSED   an action waits for the user
    APPROVED   the user said yes and the action is ready to run
    WITHDRAWN  new evidence removed the ground under an earlier approval
    HELD       sources conflict and the agent must not decide alone

Two more states record the answer after the human speaks: EXECUTED and
REJECTED. They are outcomes, not part of the invalidation cycle.

**Role after the 2026-12-10 rebuild.** `decide()` below is the pre-contest
rule engine. It no longer sits on the agent's path: the main agent judges,
and `judge.py` holds the rules it follows. `decide()` stays because
`make eval` needs a frozen baseline to compare against, and because the
offline fixture replay in `runner.py` still uses it.

The invalidation rule itself did not move: `invalidate_open_actions()` is
the same rule (an open approval whose ground changed is withdrawn before
anything can run), now applied to the actions that SQLite holds, called
from the Deep Agents flow in `core.py`.
"""

from __future__ import annotations

from datetime import timedelta

from . import models
from .diff_engine import blocking_fields, changed_fields
from .models import (
    APPROVED,
    EXECUTED,
    HELD,
    PROPOSED,
    REJECTED,
    SILENT,
    WITHDRAWN,
    ActionRequest,
    Decision,
    Directive,
    Finding,
    Notice,
    PriorState,
    hours_between,
    new_action_id,
    parse_iso,
    to_iso,
)
from .policy import Prefs


def _withdrawable(prior: PriorState, fields: list[str]) -> list[dict]:
    withdrawable = []
    for action in prior.open_actions:
        if action.get("status") not in models.OPEN_ACTION_STATES:
            continue
        action_fields = action.get("fields", [])
        if not action_fields or set(action_fields) & set(fields):
            withdrawable.append(action)
    return withdrawable


def _withdraw(action: dict, now: str, reason: str) -> dict:
    updated = dict(action)
    updated["status"] = WITHDRAWN
    updated["reason"] = reason
    updated["updated_at"] = now
    return updated


def _proposed_action(
    prior: PriorState,
    notice: Notice,
    kind: str,
    fields: list[str],
    summary: str,
    findings: list[Finding],
    now: str,
    supersedes: str | None = None,
    evidence_hash: str = "",
) -> ActionRequest:
    return ActionRequest(
        action_id=new_action_id(prior.contest_id, now, kind),
        contest_id=prior.contest_id,
        kind=kind,
        status=PROPOSED,
        fields=fields,
        summary=summary,
        evidence=[finding.to_dict() for finding in findings],
        created_at=now,
        supersedes=supersedes,
        evidence_sha256=evidence_hash,
    )


def decide(
    prior: PriorState,
    notice: Notice,
    findings: list[Finding],
    directives: list[Directive],
    prefs: Prefs,
    now,
    snapshot_sha256: str,
    snapshot_path: str = "",
    consistency: dict | None = None,
) -> Decision:
    now_iso = to_iso(now)
    evidence_hash = models.evidence_sha256(snapshot_sha256, findings, snapshot_path)
    consistency = consistency or {}
    deadline = parse_iso(notice.deadline)
    hours_left = hours_between(deadline, now)
    blocked = [directive for directive in directives if directive.blocked]
    withdrawn: list[dict] = []
    reasons: list[str] = []

    def with_consistency(decision: Decision) -> Decision:
        decision.consistency = consistency
        if consistency.get("conflict"):
            decision.reasons.append(
                "같은 공지 안에서 마감 날짜가 두 가지로 읽힙니다 (%s). 기계가 읽은 값 %s, 본문에서 읽은 값 %s."
                % (consistency.get("summary", ""), consistency.get("structured"), consistency.get("from_text"))
            )
        return decision

    def result(state: str, *, notify: bool, artifact_kinds: list[str] | None = None,
               created: list[ActionRequest] | None = None, recheck_at: str | None = None,
               extra_reason: str | None = None) -> Decision:
        if extra_reason:
            reasons.append(extra_reason)
        if blocked:
            reasons.append(
                "공지 본문에서 신분증, 계좌, 비밀번호를 요구하는 문장 %d개를 찾았습니다. "
                "지시로 읽지 않고 인용만 남겼습니다." % len(blocked)
            )
        return with_consistency(
            Decision(
                state=state,
                reasons=list(reasons),
                findings=findings,
                directives=directives,
                actions_created=created or [],
                actions_withdrawn=withdrawn,
                artifact_kinds=artifact_kinds or [],
                recheck_at=recheck_at,
                notify=notify,
                snapshot_sha256=snapshot_sha256,
            )
        )

    # 1. The same document again, byte for byte.
    if prior.last_notice_sha256 and prior.last_notice_sha256 == snapshot_sha256:
        return result(SILENT, notify=False, extra_reason="같은 공지를 다시 받았습니다. 해시가 같아 개입하지 않습니다.")

    # 2. Nothing changed.
    if not findings:
        return result(SILENT, notify=False, extra_reason="비교할 필드에 변경이 없습니다.")

    # 2.5 Two readings of the same notice disagree. Stop before judging.
    if consistency.get("conflict"):
        return result(
            HELD,
            notify=True,
            extra_reason="공지 안에서 마감 날짜가 두 갈래로 읽혀 판단을 멈춥니다. 원문 두 곳을 그대로 보여 드립니다.",
        )

    fields = changed_fields(findings)
    blockers = blocking_fields(findings)

    # 3. Submitted and nothing that affects the submission changed.
    if prior.submission_status == "submitted" and prefs.suppress_after_submission and not blockers:
        if not any(finding.field == "required_field" for finding in findings):
            return result(
                SILENT,
                notify=False,
                extra_reason="이미 제출을 마쳤고 제출 상태에 영향을 주는 변경이 없습니다.",
            )

    # 4. Eligibility got stricter. Never decide this alone.
    if blockers:
        for action in _withdrawable(prior, fields):
            withdrawn.append(_withdraw(action, now_iso, "자격 조항 변경으로 앞선 승인 요청 근거가 사라졌습니다."))
        return result(
            HELD,
            notify=True,
            extra_reason="자격 조항이 바뀌었습니다. 원문 두 곳을 나란히 두고 판단을 멈춥니다.",
        )

    # 5. A correction invalidates an approval that has not run yet.
    open_matching = _withdrawable(prior, fields)
    if open_matching:
        for action in open_matching:
            withdrawn.append(_withdraw(action, now_iso, "정정 공지로 앞선 승인 요청의 근거가 바뀌었습니다."))
        replacement = _proposed_action(
            prior,
            notice,
            kind="supersede_after_correction",
            fields=fields,
            summary="앞선 승인 요청을 철회하고 정정 내용으로 점검표를 다시 준비합니다.",
            findings=findings,
            now=now_iso,
            supersedes=open_matching[0].get("action_id"),
            evidence_hash=evidence_hash,
        )
        return result(
            PROPOSED,
            notify=True,
            created=[replacement],
            artifact_kinds=["checklist", "paste_body", "recheck_schedule"],
            extra_reason="정정 공지가 앞선 승인 요청을 무효로 만들었습니다. 철회하고 새 요청으로 대체합니다.",
        )

    # 6. New required field. Preparation is needed, so this is not held back.
    if any(finding.field == "required_field" and finding.kind == "added" for finding in findings):
        action = _proposed_action(
            prior,
            notice,
            kind="update_checklist_for_new_field",
            fields=["required_field"],
            summary="새로 요구된 제출 항목을 점검표와 붙여넣을 본문에 반영합니다.",
            findings=findings,
            now=now_iso,
            evidence_hash=evidence_hash,
        )
        return result(
            PROPOSED,
            notify=True,
            created=[action],
            artifact_kinds=["checklist", "paste_body", "recheck_schedule"],
            recheck_at=to_iso(deadline - timedelta(hours=24)),
            extra_reason="필수 제출 항목이 늘었습니다.",
        )

    # 7. Deadline moved. Only speak inside the notification window.
    if any(finding.field == "deadline" for finding in findings):
        if hours_left < 0:
            return result(
                REJECTED,
                notify=True,
                extra_reason="마감이 이미 지났습니다. 제출 대신 사후 정리와 재확인 일정만 남깁니다.",
            )
        if hours_left <= prefs.notify_window_hours:
            action = _proposed_action(
                prior,
                notice,
                kind="prepare_submission",
                fields=["deadline"],
                summary="바뀐 마감에 맞춰 제출 직전 점검표와 붙여넣을 본문을 다시 만듭니다.",
                findings=findings,
                now=now_iso,
                evidence_hash=evidence_hash,
            )
            return result(
                PROPOSED,
                notify=True,
                created=[action],
                artifact_kinds=["checklist", "paste_body", "recheck_schedule"],
                recheck_at=to_iso(deadline - timedelta(hours=24)) if hours_left > 24 else to_iso(deadline - timedelta(hours=6)),
                extra_reason="마감이 바뀌었고 알림 창 안에 들어왔습니다 (남은 %.1f시간, 창 %d시간)." % (
                    max(hours_left, 0.0), prefs.notify_window_hours),
            )
        recheck = deadline - timedelta(hours=prefs.notify_window_hours)
        return result(
            SILENT,
            notify=False,
            recheck_at=to_iso(recheck),
            extra_reason="마감은 바뀌었지만 알림 창 밖입니다. %.0f시간 뒤 다시 확인합니다." % max(
                hours_between(recheck, now), 0.0),
        )

    # 8. Only body text changed. It is data, never a task.
    if fields == ["body"] or set(fields) <= {"body", "title"}:
        if blocked:
            return result(REJECTED, notify=True,
                          extra_reason="본문에 섞인 요구 문장을 거절했습니다. 실행한 도구는 없습니다.")
        return result(SILENT, notify=False,
                      extra_reason="본문 문장만 바뀌었고 판단 대상 필드는 그대로입니다.")

    # 9. Deadline moved later, or an eligibility line was removed.
    if all(finding.severity == "info" for finding in findings):
        return result(SILENT, notify=False,
                      extra_reason="준비에 부담이 줄어드는 방향의 변경이라 개입하지 않습니다.")

    # 9. An eligibility line changed without blocking the user. Put it in
    # front of them once, and do not act on their behalf.
    if any(finding.field == "eligibility" for finding in findings) and prefs.immediate_on_eligibility:
        action = _proposed_action(
            prior,
            notice,
            kind="review_eligibility_change",
            fields=["eligibility"],
            summary="바뀐 자격 조항을 원문 그대로 보여 드리고 참가 가능 여부를 확인받습니다.",
            findings=findings,
            now=now_iso,
            evidence_hash=evidence_hash,
        )
        return result(
            PROPOSED,
            notify=True,
            created=[action],
            artifact_kinds=["checklist"],
            extra_reason="자격 조항이 바뀌었습니다. 다만 참가를 막는 문장은 아니라 확인 요청으로 올립니다.",
        )

    return result(SILENT, notify=False, extra_reason="규칙에 해당하는 변경이 없습니다.")


def apply_approval(decision: Decision, approval: dict, now_iso: str, executed: bool = False) -> list[ActionRequest]:
    """Apply the human answer to the prepared actions.

    Returns the actions with their final status. Execution here means the
    artifacts were written and the user was handed a file; nothing is sent
    to an outside service, and there is no tool that could.
    """
    answer = (approval or {}).get("decision", "approve")
    note = (approval or {}).get("note", "")
    updated: list[ActionRequest] = []
    for action in decision.actions_created:
        action = ActionRequest(**action.to_dict())
        if answer == "reject":
            action.status = REJECTED
            action.reason = note or "사용자가 거절했습니다."
        elif answer == "withdraw":
            action.status = WITHDRAWN
            action.reason = note or "사용자가 승인 요청을 철회했습니다."
        else:
            action.status = EXECUTED if executed else APPROVED
            action.reason = note or "사용자가 승인했습니다."
        updated.append(action)
    decision.actions_created = updated
    return updated


def invalidate_open_actions(
    store,
    contest_id: str,
    changed_fields: list[str],
    current_evidence: str,
    now_iso: str,
    reason: str = "정정 공지로 앞선 승인 요청의 근거가 바뀌었습니다.",
) -> list[dict]:
    """Rule 5 of this module, applied to whatever SQLite still holds open.

    The pre-contest machine read open actions off `PriorState`. In the Deep
    Agents flow the same actions are rows in `store`, and an approval may
    have been given in an earlier process. So the rule reads them from the
    database: any PROPOSED or APPROVED action whose fields overlap the fields
    that just changed is withdrawn, and the event records both evidence
    hashes so a reader can see what moved.
    """
    withdrawn: list[dict] = []
    for action in store.open_actions(contest_id):
        action_fields = action.get("fields") or []
        overlaps = not action_fields or bool(set(action_fields) & set(changed_fields))
        if not overlaps:
            continue
        store.update_action_status(action["action_id"], WITHDRAWN, reason, now_iso)
        store.log_event(
            now_iso,
            contest_id,
            "approval_invalidated",
            {
                "action_id": action["action_id"],
                "bound_evidence_sha256": action.get("evidence_sha256", ""),
                "current_evidence_sha256": current_evidence,
                "changed_fields": changed_fields,
                "reason": reason,
                "wrote_anything": False,
            },
        )
        withdrawn.append({
            **action,
            "status": WITHDRAWN,
            "reason": reason,
            "updated_at": now_iso,
            "current_evidence_sha256": current_evidence,
        })
    return withdrawn
