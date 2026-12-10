"""The same notice, a different person, a different answer.

`policy.py` says the judge-facing claim for personalization rests on this:
one notice with a different preference must produce a different action. The
two axes the label set uses are the goal (prize or participation) and the
notification window. `read_user_preferences` is how the agent sees them.
"""

from __future__ import annotations

import tempfile
from dataclasses import replace
from pathlib import Path

from submit_warden.core import CoreSession
from submit_warden.evaluate import load_case, load_labels
from submit_warden.policy import Prefs

ROOT = Path(__file__).resolve().parents[1]


def _verdict(case_id: str, **overrides):
    row = next(item for item in load_labels() if item["id"] == case_id)
    case = load_case(row)
    prefs = replace(case.prefs, **overrides)
    with tempfile.TemporaryDirectory() as work:
        work_dir = Path(work)
        session = CoreSession.open(None, work_dir / "state.sqlite", work_dir, case.now, prefs)
        session.seed(case.prior)
        source = case.notice.source_url or case.id
        session.register_source(source, case.notice_path)
        session.read_notice(case.prior.contest_id, source)
        session.read_prior_state()
        session.read_submission_status()
        return session.policy_judgment(), session


def test_a_scoring_change_moves_who_chases_the_prize_and_not_who_takes_part():
    chasing, _ = _verdict("KW-01", goal="grand_prize")
    taking_part, _ = _verdict("KW-01", goal="participation")
    assert chasing["action"] == "act"
    assert taking_part["action"] == "silent"


def test_a_deadline_far_away_is_scheduled_only_inside_the_window():
    narrow, _ = _verdict("LC-05", notify_window_hours=48)
    wide, _ = _verdict("LC-05", notify_window_hours=720)
    assert narrow["action"] == "defer"
    assert wide["action"] == "act"


def test_the_agent_can_read_the_two_axes_and_the_hours_that_are_left():
    _, session = _verdict("LC-05", notify_window_hours=48)
    payload = session.read_user_preferences()
    assert payload["goal"] == "grand_prize"
    assert payload["notify_window_hours"] == 48
    assert payload["hours_to_deadline"] == 153.0
    assert payload["inside_notify_window"] is False
    assert payload["now"] == "2026-12-18T11:00:00+09:00"


def test_the_preference_read_is_recorded_in_the_trace():
    _, session = _verdict("LC-05")
    session.read_user_preferences()
    steps = [entry["step_name"] for entry in session.trace]
    assert "tool_call" in steps
    assert session.trace[-1]["tool"] == "read_user_preferences"
