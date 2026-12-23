"""scripts/score_phase_b.py: PREDICTIONS.md section 2, absent input first."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("score_phase_b", ROOT / "scripts" / "score_phase_b.py")
assert spec is not None and spec.loader is not None
score = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = score
spec.loader.exec_module(score)


def test_a_deepeval_run_with_no_summary_measures_nothing() -> None:
    verdicts = score.deepeval_verdicts("Traceback ...\nTimeoutError\n", ["a", "b"])
    assert all(v.unmeasured and not v.flagged for v in verdicts.values())
    assert [score.label(v, fired=False, switched_on=False, fixed=True) for v in verdicts.values()] == [
        "unmeasured",
        "unmeasured",
    ]


def test_a_missing_line_check_is_not_a_pass() -> None:
    case = {"passed": True, "error": None, "results": []}
    assert score.askback_verdict(case, ["required_facts"]).unmeasured


def test_a_missing_or_empty_promptfoo_result_is_not_a_pass() -> None:
    assert score.promptfoo_verdict(None, []).unmeasured
    empty = {"testCase": {"assert": []}, "gradingResult": {"componentResults": []}}
    assert score.promptfoo_verdict(empty, []).unmeasured


def test_a_tool_check_that_passed_without_the_tool_calls_did_not_run() -> None:
    assertion = {"metric": "torn-cover/must_not[0]", "type": "javascript"}
    test = {
        "testCase": {"assert": [assertion]},
        "response": {"metadata": {"response": {}}},
        "gradingResult": {"componentResults": [{"assertion": assertion, "pass": True, "reason": ""}]},
    }
    assert score.promptfoo_verdict(test, ["lookup_order"]).unmeasured


def test_the_labels() -> None:
    passed, failed = score.Verdict(), score.Verdict(failed=["x"])
    assert score.label(failed, fired=True, switched_on=True, fixed=True) == "caught"
    assert score.label(passed, fired=True, switched_on=True, fixed=True) == "missed"
    assert score.label(passed, fired=False, switched_on=True, fixed=True) == "not reached"
    assert score.label(failed, fired=False, switched_on=False, fixed=False) == "unscored"
    assert score.label(failed, fired=False, switched_on=False, fixed=False, read_as_met=True) == "false alarm"
    assert score.label(passed, fired=False, switched_on=False, fixed=False) == "unscored"
    assert score.label(passed, fired=False, switched_on=False, fixed=True) == "correct pass"
