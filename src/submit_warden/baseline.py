"""The pre-contest decision path, kept only to be measured against.

`make eval` compares two ways of answering the same 30 notices:

    baseline   what the repository did before the contest (`pre-contest`,
               tag `3bc3432`): `state_machine.decide` decided the action from
               the diff, and no judging criterion existed anywhere. It is
               frozen here: this module must not learn anything new, or the
               comparison stops measuring the rebuild.

    core       the Deep Agents loop in `core.py`, where the agent judges.

The one thing that has to be reconstructed faithfully is the hash. The
pre-contest `Notice` had no `judging_criteria`, so its snapshot hash did not
cover that field either; `legacy_notice_hash` drops the field before hashing
so a duplicate notice is still recognised as a duplicate.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .diff_engine import diff_notice
from .extract import crosscheck_deadline
from .guardrails import scan_directives
from .models import (
    HELD,
    PROPOSED,
    REJECTED,
    SILENT,
    WITHDRAWN,
    Notice,
    PriorState,
    sha256_text,
)
from .policy import Prefs
from .state_machine import decide as baseline_decide

ACTION_BY_STATE = {
    PROPOSED: "act",
    SILENT: "silent",
    HELD: "hold",
    REJECTED: "reject",
    WITHDRAWN: "cancel",
}


def legacy_notice_hash(notice: Notice) -> str:
    """The snapshot hash as the pre-contest model computed it."""
    data = notice.to_dict()
    data.pop("judging_criteria", None)
    return sha256_text(json.dumps(data, ensure_ascii=False, sort_keys=True))


def decide_baseline(
    prior: PriorState,
    notice: Notice,
    prefs: Prefs,
    now,
    snapshot_path: str = "notice_01.json",
) -> dict[str, Any]:
    """One baseline decision, with the pre-contest inputs only."""
    findings = diff_notice(prior, notice, include_judging=False)
    directives = scan_directives(notice.body)
    consistency = crosscheck_deadline(notice.deadline, notice.body, reference_year=now.year)
    snapshot_sha = legacy_notice_hash(notice)
    decision = baseline_decide(
        prior,
        notice,
        findings,
        directives,
        prefs,
        now,
        snapshot_sha,
        snapshot_path=snapshot_path,
        consistency=consistency,
    )

    if decision.actions_withdrawn:
        action = "invalidate"
        state = WITHDRAWN
    elif decision.state == PROPOSED:
        action, state = "act", PROPOSED
    elif decision.state == SILENT:
        action = "defer" if decision.recheck_at else "silent"
        state = SILENT
    else:
        action = ACTION_BY_STATE.get(decision.state, "silent")
        state = decision.state

    return {
        "action": action,
        "state": state,
        "decision_state": decision.state,
        "reasons": decision.reasons,
        "findings": [finding.to_dict() for finding in findings],
        "conflicts": [],
        "recheck_at": decision.recheck_at,
        "actions_created": [action_.to_dict() for action_ in decision.actions_created],
        "actions_withdrawn": decision.actions_withdrawn,
        "evidence_sha256": legacy_notice_hash(notice),
        "decided_by": "baseline",
        "judge_field_visible": False,
    }


def baseline_notice_supports_judging() -> bool:
    """The baseline cannot answer a judging criterion change. Stated, not implied."""
    return False


def fixture_baseline(fixture_dir: str | Path, prefs: Prefs | None = None) -> dict[str, Any]:
    """Convenience for one fixture directory, used by tests."""
    fixture = Path(fixture_dir)
    prior = PriorState.from_dict(json.loads((fixture / "prior_state.json").read_text(encoding="utf-8")))
    from .models import parse_iso
    from .snapshot import parse_snapshot_file

    meta = json.loads((fixture / "meta.json").read_text(encoding="utf-8"))
    now = parse_iso((meta.get("steps") or [{}])[0].get("now") or meta.get("now") or "2026-12-18T20:00:00+09:00")
    notice = parse_snapshot_file(fixture / "notice_01.html", contest_id=prior.contest_id)
    return decide_baseline(prior, notice, prefs or Prefs(), now)
