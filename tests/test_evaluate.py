"""`make eval` itself: the labels, the two paths, and the numbers they produce.

The exact counts are pinned because they are quoted in the submission. If a
change to the judgement, the diff or the conflict reader moves them, this
test fails and the document has to be updated with the new numbers instead of
quietly disagreeing with them.
"""

from __future__ import annotations

import json
from pathlib import Path

from submit_warden.evaluate import (
    BUCKET_BY_ACTION,
    load_labels,
    merge_reports,
    render_markdown,
    run_eval,
    score,
)
from submit_warden.judge import ACTION_TO_STATE

ROOT = Path(__file__).resolve().parents[1]

BASELINE_WRONG = {"KW-01", "KW-03", "KW-06", "CG-04", "RL-02", "RL-03"}


def test_the_label_set_keeps_its_shape():
    rows = load_labels()
    assert len(rows) == 30
    buckets = {}
    for row in rows:
        buckets[row["action_group"]] = buckets.get(row["action_group"], 0) + 1
    assert buckets == {"act": 10, "silent": 12, "hold": 5, "approval": 3}


def test_every_label_pair_is_consistent_with_the_state_map():
    for row in load_labels():
        assert ACTION_TO_STATE[row["expected_action"]] == row["expected_state"], row["id"]
        assert BUCKET_BY_ACTION[row["expected_action"]] == row["action_group"], row["id"]


def test_the_baseline_comparison_really_could_not_answer():
    """Three of the six are invisible to it: no judging criteria field at all."""
    rows = {row["id"]: row for row in load_labels()}
    for cid in ("KW-01", "KW-03", "RL-02"):
        assert rows[cid]["changed_field"] == "judging_criteria"


def test_run_eval_produces_the_numbers_quoted_in_the_report(tmp_path: Path):
    report = run_eval(judge="policy", work_root=tmp_path)
    core = report["core"]
    baseline = report["baseline"]
    assert core["action_accuracy"] == 1.0, core["errors"]
    assert baseline["action_hits"] == 24
    assert {error["id"] for error in baseline["errors"]} == BASELINE_WRONG
    assert core["per_bucket"]["approval"]["hit"] == 3
    assert baseline["per_bucket"]["hold"]["hit"] == 1
    assert core["claims"]["silent"] == {"total": 12, "hit": 12}
    assert core["claims"]["hold"] == {"total": 5, "hit": 5}
    assert core["claims"]["invalidation"] == {"total": 1, "hit": 1}


def test_the_report_says_which_judge_produced_the_numbers(tmp_path: Path):
    report = run_eval(judge="policy", work_root=tmp_path)
    markdown = render_markdown(report)
    assert "판단 방식 `policy`" in markdown
    assert "침묵해야 할 변경 12건 중 침묵 | 12건" in markdown
    assert "승인 뒤 원문이 바뀐 1건 중 승인 무효화 | 1건" in markdown
    assert "오답 없음." in markdown


def test_the_two_paths_disagree_exactly_where_the_rebuild_added_a_reading(tmp_path: Path):
    report = run_eval(judge="policy", work_root=tmp_path)
    differences = [item["id"] for item in report["comparison"] if item["baseline"] != item["core"]]
    assert set(differences) == BASELINE_WRONG


def test_the_core_answer_carries_its_evidence(tmp_path: Path):
    report = run_eval(judge="policy", work_root=tmp_path)
    kw06 = report["answers"]["core"]["KW-06"]
    assert kw06["conflicts"] and kw06["conflicts"][0]["quote_a"]
    lc06 = report["answers"]["core"]["LC-06"]
    assert lc06["actions_withdrawn"], "the earlier approval has to be withdrawn"
    assert lc06["state"] == "WITHDRAWN"


def test_results_files_are_written_where_the_makefile_points(tmp_path: Path):
    from submit_warden.evaluate import write_results

    report = run_eval(judge="policy", work_root=tmp_path / "work")
    paths = write_results(report, tmp_path / "out")
    payload = json.loads(Path(paths["json"]).read_text(encoding="utf-8"))
    assert payload["core"]["action_hits"] == 30
    assert Path(paths["markdown"]).read_text(encoding="utf-8").startswith("# make eval")


def test_part_runs_merge_into_the_same_report_as_one_run(tmp_path: Path):
    """A split over a command time cap must not change a single number."""
    ids = [row["id"] for row in load_labels()]
    head, tail = ids[:9], ids[9:]
    first = run_eval(judge="policy", work_root=tmp_path / "first", only=head)
    second = run_eval(judge="policy", work_root=tmp_path / "second", only=tail)
    parts = []
    for name, part in (("first", first), ("second", second)):
        path = tmp_path / (name + ".json")
        path.write_text(json.dumps(part, ensure_ascii=False), encoding="utf-8")
        parts.append(path)
    merged = merge_reports(parts)
    whole = run_eval(judge="policy", work_root=tmp_path / "whole")
    assert merged["core"]["action_hits"] == whole["core"]["action_hits"] == 30
    assert merged["baseline"]["action_hits"] == whole["baseline"]["action_hits"]
    assert merged["core"]["errors"] == whole["core"]["errors"]
    assert merged["comparison"] == whole["comparison"]
    assert "2묶음" in merged["judge"]["note"]


def test_a_recorded_verdict_replays_through_the_same_gate(tmp_path: Path, monkeypatch):
    """`--judge replay` reads a recorded verdict and still meets the code gate.

    The record here is a fixture, not a model run: the point is the reading
    path, not the number it produces.
    """
    from submit_warden import evaluate as ev

    rows = {row["id"]: row for row in load_labels()}
    case = ev.load_case(rows["KW-06"])
    monkeypatch.setattr(ev, "REPLAY_CACHE", tmp_path / "cache")
    ev._write_cache(case, {
        "model": "test:fixture",
        "action": "hold",
        "reason": "ZIP 상한이 20GB와 32GiB로 갈립니다.",
        "quotes": "",
        "unverified": [],
        "recheck_at": "",
        "recorded_at": "2026-12-10T00:00:00+09:00",
    })
    answer = ev.run_core(case, tmp_path / "work", judge="replay")
    assert answer["action"] == "hold", answer
    assert answer["state"] == "HELD"
    assert answer["decided_by"] == "replay:test:fixture"


def test_a_case_with_no_record_is_not_scored_as_a_guess(tmp_path: Path, monkeypatch):
    from submit_warden import evaluate as ev

    rows = {row["id"]: row for row in load_labels()}
    case = ev.load_case(rows["KW-01"])
    monkeypatch.setattr(ev, "REPLAY_CACHE", tmp_path / "empty-cache")
    answer = ev.run_core(case, tmp_path / "work", judge="replay")
    assert answer["action"] == "silent"
    assert answer["decided_by"] == "replay-missing"
    score_of = score([rows["KW-01"]], {"KW-01": answer})
    assert score_of["action_hits"] == 0
