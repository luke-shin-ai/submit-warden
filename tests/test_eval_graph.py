"""The graph run and the policy run must agree, and the numbers must not drift.

`--judge graph` runs the real Deep Agents graph with a scripted model, so it
is slower than `--judge policy`. This test runs it on three cases: one that
acts, one that holds on a contradiction, one that invalidates an approval.
If the graph and the written rules ever disagree, one of them is wrong and
the submission would be quoting a number the code no longer produces.
"""

from __future__ import annotations

import json
from pathlib import Path

from submit_warden.evaluate import load_labels, run_eval

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ["LC-02", "KW-06", "LC-06"]


def test_the_graph_path_reaches_the_same_verdicts_as_the_written_rules(tmp_path: Path):
    policy = run_eval(judge="policy", work_root=tmp_path / "policy", only=SAMPLE)
    graph = run_eval(judge="graph", work_root=tmp_path / "graph", only=SAMPLE)
    for cid in SAMPLE:
        assert policy["answers"]["core"][cid]["action"] == graph["answers"]["core"][cid]["action"], cid
        assert graph["answers"]["core"][cid]["decided_by"] == "agent", cid
    assert graph["core"]["action_accuracy"] == 1.0


def test_an_executed_action_still_scores_as_the_judged_state(tmp_path: Path):
    """An approval is a later stage; the label scores the judgement."""
    graph = run_eval(judge="graph", work_root=tmp_path, only=["LC-02"])
    answer = graph["answers"]["core"]["LC-02"]
    assert answer["state"] == "PROPOSED"
    assert answer["machine_state"] in ("PROPOSED", "EXECUTED")


def test_the_committed_results_file_matches_the_current_code(tmp_path: Path):
    """The report in eval/results is quoted in the submission; keep it true."""
    committed = sorted((ROOT / "eval" / "results").glob("eval-*-policy.json"))
    if not committed:
        return
    latest = json.loads(committed[-1].read_text(encoding="utf-8"))
    fresh = run_eval(judge="policy", work_root=tmp_path)
    assert latest["core"]["action_hits"] == fresh["core"]["action_hits"]
    assert latest["baseline"]["action_hits"] == fresh["baseline"]["action_hits"]
    assert latest["labels"] == fresh["labels"]
