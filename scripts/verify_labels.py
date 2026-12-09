#!/usr/bin/env python3
"""Verify the 30-row label set.

Checks
  1. eval/labels.csv has 30 rows and the required columns.
  2. Action groups are 10 act / 12 silent / 5 hold / 3 approval.
  3. Every row has one expected_action and a state the state machine knows.
  4. Every source_type is real or reconstructed, and a reconstructed row
     names exactly the one field it varied.
  5. No email address, personal name, phone number, message id, invitation
     code, or application number survives in any cell.
  6. Each case folder parses as the repository's PriorState and Notice.

Run from the repository root:

    python scripts/verify_labels.py
"""

from __future__ import annotations

import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from submit_warden.models import Notice, PriorState  # noqa: E402

EVAL = REPO / "eval"
LABELS = EVAL / "labels.csv"

REQUIRED_COLUMNS = [
    "id", "contest", "profile", "source_type", "variant_field", "changed_field",
    "action_group", "expected_action", "expected_state", "prior_deadline",
    "prior_required_fields", "prior_eligibility", "prior_judging_criteria", "prior_submission_status",
    "notice_title", "notice_url", "notice_posted_at", "notice_deadline",
    "notice_required_fields", "notice_judging_criteria", "observed_at", "notify_window_hours",
    "evidence_source", "evidence_excerpt", "rationale", "case_json",
]

GROUP_TARGET = {"act": 10, "silent": 12, "hold": 5, "approval": 3}

ACTION_STATE = {
    "act": "PROPOSED",
    "silent": "SILENT",
    "defer": "SILENT",
    "hold": "HELD",
    "reject": "REJECTED",
    "cancel": "WITHDRAWN",
    "invalidate": "WITHDRAWN",
}
ACTION_GROUP = {
    "act": "act",
    "silent": "silent",
    "defer": "hold",
    "hold": "hold",
    "reject": "approval",
    "cancel": "approval",
    "invalidate": "approval",
}

# Personal and account identifiers that must not appear in a public example set.
MASK_PATTERNS = [
    ("email", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    ("name_ko", re.compile(r"Luke Shin|루크|요타맨")),
    ("name_en", re.compile(r"\b(luke|luck|ilsoon)\b", re.IGNORECASE)),
    ("handle", re.compile(r"luke-shin|luke-shin|luke-shin-ai", re.IGNORECASE)),
    ("phone_kr", re.compile(r"01[016789][-.\s]?\d{3,4}[-.\s]?\d{4}")),
    ("message_id", re.compile(r"\b1a[0-9a-f]{14,}\b")),
    ("rfc822_id", re.compile(r"<[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+>")),
    ("application_no", re.compile(r"AI\d{2}-[A-Z]-\d{4}(?!\*)")),
    ("invite_code", re.compile(r"\b[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}\b")),
    ("resident_no", re.compile(r"\b\d{6}[-]\d{7}\b")),
]

failures: list[str] = []


def fail(message: str) -> None:
    failures.append(message)


def main() -> int:
    if not LABELS.exists():
        print(f"missing {LABELS}")
        return 1

    with LABELS.open(encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        columns = reader.fieldnames or []
        rows = list(reader)

    # 1. shape
    if len(rows) != 30:
        fail(f"row count is {len(rows)}, expected 30")
    for column in REQUIRED_COLUMNS:
        if column not in columns:
            fail(f"missing column {column}")

    ids = [r["id"] for r in rows]
    if len(set(ids)) != len(ids):
        fail("duplicate id")
    for cid in ids:
        if not re.fullmatch(r"[A-Z]{2,3}-\d{2}", cid):
            fail(f"id does not match the naming rule: {cid}")

    # 2. distribution
    groups = Counter(r["action_group"] for r in rows)
    if dict(groups) != GROUP_TARGET:
        fail(f"action_group distribution is {dict(groups)}, expected {GROUP_TARGET}")

    # 3. one answer per row and known states
    actions = Counter(r["expected_action"] for r in rows)
    for row in rows:
        action = row["expected_action"]
        if action not in ACTION_STATE:
            fail(f"{row['id']}: unknown expected_action {action}")
            continue
        if ACTION_GROUP[action] != row["action_group"]:
            fail(f"{row['id']}: action_group {row['action_group']} does not match {action}")
        if ACTION_STATE[action] != row["expected_state"]:
            fail(f"{row['id']}: expected_state {row['expected_state']} does not match {action}")
        if row["profile"] not in {"A", "B", "C"}:
            fail(f"{row['id']}: unknown profile {row['profile']}")
        expected_window = "48" if row["profile"] == "B" else "720"
        if row["notify_window_hours"] != expected_window:
            fail(f"{row['id']}: notify_window_hours {row['notify_window_hours']} does not match profile {row['profile']}")
        if action == "defer" and not row["defer_until"]:
            fail(f"{row['id']}: defer without defer_until")
        if action == "defer" and row["profile"] != "B":
            fail(f"{row['id']}: defer outside the 48 hour profile")
        if action == "hold" and row["defer_until"]:
            fail(f"{row['id']}: conflict hold carries a defer_until")
        if row["action_group"] == "approval" and not row["approval_decision"]:
            fail(f"{row['id']}: approval case without approval_decision")
        if row["action_group"] != "approval" and row["approval_decision"]:
            fail(f"{row['id']}: approval_decision outside the approval group")
        for key in ("evidence_excerpt", "rationale", "evidence_source", "notice_url"):
            if not row[key].strip():
                fail(f"{row['id']}: empty {key}")

    # 4. source types
    sources = Counter(r["source_type"] for r in rows)
    for row in rows:
        if row["source_type"] not in {"real", "reconstructed"}:
            fail(f"{row['id']}: source_type {row['source_type']} is not real or reconstructed")
        if row["source_type"] == "reconstructed" and not row["variant_field"].strip():
            fail(f"{row['id']}: reconstructed without variant_field")
        if row["source_type"] == "real" and row["variant_field"].strip():
            fail(f"{row['id']}: real case carries a variant_field")

    # 5. masking
    mask_hits = 0
    for row in rows:
        for column, value in row.items():
            for name, pattern in MASK_PATTERNS:
                for match in pattern.finditer(value or ""):
                    mask_hits += 1
                    fail(f"{row['id']}: {name} leaked in {column}: {match.group(0)}")

    # 6. case folder parses with the repository's own models
    case_dirs = [p for p in (EVAL / "cases").iterdir() if p.is_dir()]
    if len(case_dirs) != len(rows):
        fail(f"case folders {len(case_dirs)} != rows {len(rows)}")
    for row in rows:
        folder = EVAL / "cases" / row["id"]
        prior_path = folder / "prior_state.json"
        notice_path = folder / "notice_01.json"
        if not prior_path.exists() or not notice_path.exists():
            fail(f"{row['id']}: missing case json")
            continue
        prior = PriorState.from_dict(json.loads(prior_path.read_text(encoding="utf-8")))
        notice = Notice.from_dict(json.loads(notice_path.read_text(encoding="utf-8")))
        if prior.contest_id != row["contest"] or notice.contest_id != row["contest"]:
            fail(f"{row['id']}: contest_id mismatch between csv and case json")
        if prior.deadline != row["prior_deadline"]:
            fail(f"{row['id']}: prior deadline mismatch")
        if notice.deadline != row["notice_deadline"]:
            fail(f"{row['id']}: notice deadline mismatch")
        if prior.submission_status != row["prior_submission_status"]:
            fail(f"{row['id']}: submission_status mismatch")
        if prior.open_actions and row["action_group"] != "approval":
            fail(f"{row['id']}: open action outside the approval group")

    print("rows:", len(rows))
    print("columns:", len(columns))
    print("action_group:", dict(groups))
    print("expected_action:", dict(actions))
    print("source_type:", dict(sources))
    print("profile:", dict(Counter(r["profile"] for r in rows)))
    print("contest:", dict(Counter(r["contest"] for r in rows)))
    print("reconstructed ids:", [r["id"] for r in rows if r["source_type"] == "reconstructed"])
    print("case folders:", len(case_dirs))
    print("mask hits (email/name/phone/ids):", mask_hits)

    if failures:
        print("\nFAIL")
        for message in failures:
            print(" -", message)
        return 1
    print("\nOK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
