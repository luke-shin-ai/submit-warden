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
