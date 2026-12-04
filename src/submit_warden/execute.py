"""Executing a prepared action only against the evidence it was approved on.

The approval is bound to a hash of the snapshot and the findings. When the
tool is about to run, the executor recomputes that hash from the current
snapshot. If anything moved, the approval is void: the action is turned into
WITHDRAWN and nothing is written or sent. This holds even when the human
clicked approve after the correction arrived.
"""

from __future__ import annotations

from typing import Callable

from .models import ActionRequest, EXECUTED, WITHDRAWN, evidence_sha256
from .store import Store


def bound_evidence(action: dict | ActionRequest) -> str:
    if isinstance(action, ActionRequest):
        return action.evidence_sha256
    return action.get("evidence_sha256", "")


def execute_action(
    store: Store,
    action: dict | ActionRequest,
    current_evidence: str,
    now_iso: str,
    executor: Callable[[dict], None] | None = None,
) -> dict:
    data = action.to_dict() if isinstance(action, ActionRequest) else dict(action)
    bound = bound_evidence(data)
    current = current_evidence

    if data.get("status") not in ("PROPOSED", "APPROVED"):
        reason = "이미 %s 상태인 요청이라 실행하지 않았습니다." % data.get("status")
        return {
            "executed": False,
            "status": data.get("status"),
            "reason": reason,
            "bound_evidence_sha256": bound,
            "current_evidence_sha256": current,
        }

    if not bound:
        reason = "승인 증거 해시가 없는 요청이라 실행하지 않았습니다."
        store.update_action_status(data["action_id"], WITHDRAWN, reason, now_iso)
        return {"executed": False, "status": WITHDRAWN, "reason": reason,
                "bound_evidence_sha256": bound, "current_evidence_sha256": current}

    if bound != current:
        reason = (
            "승인 시점 증거 해시 %s 와 지금 증거 해시 %s 가 다릅니다. "
            "승인은 요청이 아니라 그 시점의 증거에 붙으므로 실행하지 않았습니다."
            % (bound[:12], current[:12])
        )
        store.update_action_status(data["action_id"], WITHDRAWN, reason, now_iso)
        store.log_event(
            now_iso,
            data["contest_id"],
            "execution_blocked",
            {
                "action_id": data["action_id"],
                "bound_evidence_sha256": bound,
                "current_evidence_sha256": current,
                "wrote_anything": False,
                "reason": reason,
            },
        )
        return {
            "executed": False,
            "status": WITHDRAWN,
            "reason": reason,
            "bound_evidence_sha256": bound,
            "current_evidence_sha256": current,
        }

    if executor:
        executor(data)

    store.update_action_status(data["action_id"], EXECUTED, "승인 시점 증거와 현재 증거가 같아 실행했습니다.", now_iso)
    store.log_event(
        now_iso,
        data["contest_id"],
        "executed",
        {
            "action_id": data["action_id"],
            "evidence_sha256": current,
            "wrote_anything": True,
        },
    )
    return {
        "executed": True,
        "status": EXECUTED,
        "reason": "승인 시점 증거와 현재 증거가 같아 실행했습니다.",
        "bound_evidence_sha256": bound,
        "current_evidence_sha256": current,
    }


def current_evidence(snapshot_sha256: str, findings: list, snapshot_path: str = "") -> str:
    return evidence_sha256(snapshot_sha256, findings, snapshot_path)
