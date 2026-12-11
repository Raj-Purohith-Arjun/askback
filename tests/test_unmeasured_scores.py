"""The sweep for unmeasured parts in averaged scores: a part with no verdict adds no value.

Every score in a report is an average of parts: a result of its checks, a turn of its results,
the judge of its dimensions, a sample of its turns, a case of its samples, a run and a suite of
their cases. A part that reached no verdict used to be averaged in anyway, as whatever value it
happened to carry. A skipped result carried 1.0, and a conversation-history turn passed at 0.83:
the mean of a schema check that had measured nothing and a policy that measured 0.67, under a
0.7 threshold. A turn only weightless gates had graded scored 1.0. An unmeasured case carried its
held turn's 1.0 into HR's mean, and an errored one a 0.0 into Onyx's and PrivateGPT's. The rule
("A score exists only where a verdict does", `evaluation/base.py`): such a part is left out of the
denominator, and an average with nothing left in it is None, never a number.

Two halves, as `tests/test_list_reads.py` has:

- **Every average is on the list.** A scan of `src/askback` finds every division by a `sum()` or
  a `len()` and every call to `mean_of`, and each must be classified below: either an average of
  scores, held to the rule by a test here, or not one, with the reason. A new average fails until
  someone decides which it is.
- **Each average of scores leaves an unmeasured part out.** It is run on parts where the
  unmeasured ones carry a poison value (NaN, or the 1.0 a skip used to have), and must equal the
  mean of the measured parts, or None when there are none.
"""

from __future__ import annotations

import ast
import math
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

import pytest

from askback.adapters.scripted import ScriptedAdapter
from askback.core.contracts import ChatResponse, ResponseStatus
from askback.datasets.schema import Expectations, TestCase, Turn
from askback.evaluation.base import Check, EvalResult, Evaluator, mean_of
from askback.evaluation.calibration import Agreement
from askback.evaluation.engine import EvaluationEngine
from askback.evaluation.llm_judge import DIMENSIONS, Judge, JudgeVerdict, LLMJudgeEvaluator
from askback.evaluation.regression import Baseline, RegressionComparator
from askback.evaluation.results import CaseResult, RunReport
from askback.evaluation.rule_based import RuleBasedEvaluator
from askback.evaluation.safety_eval import SafetyEvaluator
from askback.reporting.html_report import render_html
from askback.reporting.markdown_report import render_markdown
from askback.runner import TestRunner

SRC = Path(__file__).parent.parent / "src" / "askback"
NAN = float("nan")

# --------------------------------------------------------------------------- #
# Every average is on the list
# --------------------------------------------------------------------------- #

#: An average of scores, and the aggregate below that holds it to the rule.
SCORE_AVERAGES: dict[str, str] = {
    "evaluation/base.py:mean_of": "mean_of",
    "evaluation/base.py:Evaluator.build": "result of its checks",
    "evaluation/engine.py:EvaluationEngine.weighted_score": "turn of its results",
    "evaluation/llm_judge.py:LLMJudgeEvaluator._grade": "judge of its dimensions",
    "runner/test_runner.py:TestRunner._run_sample": "runner",
    "runner/test_runner.py:TestRunner.run_case": "runner",
    "evaluation/results.py:RunReport.summary": "run of its cases",
    "evaluation/results.py:RunReport.by_suite": "suite of its cases",
    "evaluation/results.py:RunReport.by_evaluator": "evaluator of its results",
}

#: Not an average of scores, and why the rule does not reach it.
NOT_SCORE_AVERAGES: dict[str, str] = {
    "core/text.py:jaccard": "text similarity of two token sets",
    "core/text.py:coverage": "share of a claim's tokens found in a source",
    "evaluation/llm_judge.py:_f1": "token overlap with the reference answer",
    "evaluation/llm_judge.py:_numeric_agreement": "share of the reference's figures in the reply",
    "evaluation/rag_eval.py:RagEvaluator.evaluate": "partial credit over a declared list, "
    "graded only when the list it reads was sent (tests/test_list_reads.py)",
    "evaluation/rag_eval.py:groundedness": "share of the reply's claims a passage supports",
    "evaluation/rule_based.py:RuleBasedEvaluator.evaluate": "partial credit over a declared list "
    "(tools, facts), graded only when what it reads was sent (tests/test_list_reads.py)",
    "evaluation/calibration.py:cohens_kappa": "agreement over labels that were judged; an "
    "unjudged one is left out before this (`calibrate`)",
    "evaluation/results.py:RunReport.summary:latency": "latency, not a score",
    "evaluation/results.py:RunReport.by_suite:pass_rate": "a count of passes over all cases: an "
    "unmeasured case is not a pass, and leaving it out would raise the rate",
}


def _is_call(node: ast.AST, *names: str) -> bool:
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in names


def _sites(node: ast.AST, where: str, scope: tuple[str, ...] = ()) -> Iterator[str]:
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
        scope = (*scope, node.name)
    site = f"{where}:{'.'.join(scope)}"
    if (
        isinstance(node, ast.BinOp)
        and isinstance(node.op, ast.Div)
        and (_is_call(node.left, "sum", "len") or _is_call(node.right, "sum", "len"))
    ):
        text = ast.unparse(node)
        yield (
            f"{site}:latency" if "latency" in text
            else f"{site}:pass_rate" if "c.passed" in text
            else site
        )
    if _is_call(node, "mean_of"):
        yield site
    for child in ast.iter_child_nodes(node):
        yield from _sites(child, where, scope)


def _averages() -> Iterator[str]:
    """`file:qualname` of every division by a sum or a length, and every `mean_of` call."""
    for path in sorted(SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        yield from _sites(tree, path.relative_to(SRC).as_posix())


def test_every_average_in_the_framework_is_classified() -> None:
    found = set(_averages())
    unlisted = found - SCORE_AVERAGES.keys() - NOT_SCORE_AVERAGES.keys()
    assert not unlisted, (
        "An average nobody has classified. If it averages scores, an unmeasured part must not "
        "add a value: use `mean_of`, add it to SCORE_AVERAGES and to the aggregates tested "
        "here. If not, add it to NOT_SCORE_AVERAGES with the reason:\n  "
        + "\n  ".join(sorted(unlisted))
    )
    gone = (SCORE_AVERAGES.keys() | NOT_SCORE_AVERAGES.keys()) - found
    assert not gone, "Listed but no longer found; take it off the list:\n  " + "\n  ".join(sorted(gone))


def test_every_score_average_is_held_to_the_rule_here() -> None:
    tested = {a.name for a in AGGREGATES} | {"runner"}
    assert set(SCORE_AVERAGES.values()) <= tested


# --------------------------------------------------------------------------- #
# Each average of scores leaves an unmeasured part out
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Part:
    """One part of an average: its score, and whether it reached a verdict."""

    score: float
    measured: bool = True


@dataclass(frozen=True)
class Aggregate:
    name: str
    #: Builds the thing from its parts the way the framework would, and returns its score.
    of: Callable[[Sequence[Part]], float | None]
    #: The most parts it can take (the judge has five dimensions).
    most: int = 99


def _check(i: int, score: float) -> Check:
    return Evaluator.check(f"c{i}", score >= 0.5, score=score)


class _Built(Evaluator):
    name: ClassVar[str] = "built"

    def evaluate(self, case: TestCase, turn: Turn, response: ChatResponse) -> EvalResult:
        raise NotImplementedError


def _result_of(parts: Sequence[Part]) -> float | None:
    checks = [_check(i, p.score) for i, p in enumerate(parts) if p.measured]
    # An unmeasured check is a name and a reason: there is no score to hand it.
    gaps = {f"c{i}": "not sent" for i, p in enumerate(parts) if not p.measured}
    return _Built().build(checks, gaps).score


def _results(parts: Sequence[Part]) -> list[EvalResult]:
    results = []
    for i, part in enumerate(parts):
        if part.measured:
            results.append(EvalResult(f"e{i}", score=part.score, checks=[_check(i, part.score)]))
            continue
        skipped = EvalResult(f"e{i}", skipped=True)
        skipped.score = part.score  # what a skip used to carry, or a producer that sets one
        results.append(skipped)
    return results


def _turn_of(parts: Sequence[Part]) -> float | None:
    return EvaluationEngine([]).weighted_score(_results(parts))


def _turn_with_weightless_gates(parts: Sequence[Part]) -> float | None:
    """An unmeasured part as a gate that graded the reply and weighs nothing in the score."""
    results = [
        r if p.measured else EvalResult("pii_egress", score=p.score, checks=[_check(0, 1.0)])
        for r, p in zip(_results(parts), parts, strict=True)
    ]
    return EvaluationEngine([]).weighted_score(results)


class _Scores(Judge):
    identity = "scripted"

    def __init__(self, parts: Sequence[Part], *, listed: bool) -> None:
        self.parts, self.listed = parts, listed

    def score(self, turn: Turn, response: ChatResponse, rounds: Sequence[Any] = ()) -> JudgeVerdict:
        scores = {d: p.score for d, p in zip(DIMENSIONS, self.parts, strict=False)}
        unmeasured = {d: "x" for d, p in zip(DIMENSIONS, self.parts, strict=False) if not p.measured}
        if not self.listed:
            # A model that left the dimension out of its reply: no score, and nothing said.
            scores = {d: s for d, s in scores.items() if d not in unmeasured}
            unmeasured = {}
        # Dimensions past the parts were not asked about at all.
        unmeasured.update({d: "x" for d in DIMENSIONS[len(self.parts) :]})
        return JudgeVerdict(scores, "", unmeasured=unmeasured)


def _judge(*, listed: bool) -> Callable[[Sequence[Part]], float | None]:
    def of(parts: Sequence[Part]) -> float | None:
        turn = Turn(user="q", expect=Expectations(reference_answer="a"))
        result = LLMJudgeEvaluator(judge=_Scores(parts, listed=listed)).evaluate(
            TestCase(id="c", turns=[turn]), turn, ChatResponse(reply="a", conversation_id="c")
        )
        return result.score

    return of


def _case(i: int, part: Part, outcome: str) -> CaseResult:
    case = CaseResult(case_id=f"c{i}", suite="s", message="", score=part.score, passed=outcome == "pass")
    case.error = "could not run" if outcome == "error" else None
    case.unmeasured = "held" if outcome == "unmeasured" else None
    return case


def _report(parts: Sequence[Part], unmeasured_as: str) -> RunReport:
    cases = [
        _case(i, p, ("pass" if p.score >= 0.5 else "fail") if p.measured else unmeasured_as)
        for i, p in enumerate(parts)
    ]
    return RunReport(run_id="r", cases=cases)


def _by_evaluator(parts: Sequence[Part]) -> float | None:
    case = CaseResult(case_id="c", suite="s", message="", results=[
        EvalResult("e", score=r.score, checks=r.checks, skipped=r.skipped) for r in _results(parts)
    ])
    for result, part in zip(case.results, parts, strict=True):
        result.score = part.score if not part.measured else result.score
    row = RunReport(run_id="r", cases=[case]).by_evaluator().get("e")
    return None if row is None else row["mean_score"]


AGGREGATES = [
    Aggregate("mean_of", lambda parts: mean_of(p.score if p.measured else None for p in parts)),
    Aggregate("result of its checks", _result_of),
    Aggregate("turn of its results", _turn_of),
    Aggregate("turn of its results, gates weighing nothing", _turn_with_weightless_gates),
    Aggregate("judge of its dimensions", _judge(listed=True), most=len(DIMENSIONS)),
    Aggregate("judge, dimensions not returned", _judge(listed=False), most=len(DIMENSIONS)),
    Aggregate("run of its cases", lambda p: _report(p, "unmeasured").summary()["mean_score"]),
    Aggregate("run of its cases, errors", lambda p: _report(p, "error").summary()["mean_score"]),
    Aggregate(
        "suite of its cases",
        lambda p: _report(p, "unmeasured").by_suite().get("s", {}).get("mean_score"),
    ),
    Aggregate("evaluator of its results", _by_evaluator),
]

#: The first is the finding: a measured 0.67 beside an unmeasured part that carried 1.0.
PARTS = {
    "the 0.83 turn": [Part(0.67), Part(1.0, measured=False)],
    "a poisoned part": [Part(1.0), Part(0.0), Part(NAN, measured=False)],
    "only unmeasured": [Part(1.0, measured=False), Part(NAN, measured=False)],
    "all measured": [Part(0.25), Part(0.75)],
}


@pytest.mark.parametrize("parts", list(PARTS.values()), ids=list(PARTS))
@pytest.mark.parametrize("aggregate", AGGREGATES, ids=[a.name for a in AGGREGATES])
def test_an_unmeasured_part_adds_no_value_to_an_average(
    aggregate: Aggregate, parts: list[Part]
) -> None:
    got = aggregate.of(parts[: aggregate.most])
    measured = [p.score for p in parts if p.measured]
    if not measured:
        assert got is None, f"{aggregate.name}: nothing was measured, and it scored {got}"
        return
    assert got is not None and not math.isnan(got), f"{aggregate.name}: {got}"
    assert got == pytest.approx(sum(measured) / len(measured), abs=1e-4), aggregate.name


def _judge_result(reference: str, reply: str, judge: Judge | None = None) -> EvalResult:
    turn = Turn(user="q", expect=Expectations(reference_answer=reference))
    return LLMJudgeEvaluator(judge=judge).evaluate(
        TestCase(id="c", turns=[turn]), turn, ChatResponse(reply=reply, conversation_id="c")
    )


def test_reasoning_is_unmeasured_when_the_reference_has_no_figures() -> None:
    """F55: it was given correctness's score, so correctness counted twice in the mean.

    The case wrote no figure, so it did not ask for this, and the gap does not hold the turn.
    """
    result = _judge_result("Ask the help desk for a refund.", "The desk gives a refund in 3 days.")

    scores = {c.name: c.score for c in result.checks}
    assert set(scores) == {"correctness", "completeness", "clarity"}
    assert "figures" in result.unmeasured["reasoning"]
    assert result.score == pytest.approx(sum(scores.values()) / 3, abs=1e-3)
    assert result.score != pytest.approx((sum(scores.values()) + scores["correctness"]) / 4, abs=1e-2)
    assert "reasoning" not in result.declared_unmeasured


@pytest.mark.parametrize(("reply", "expected"), [("It takes 30 days.", 0.5), ("It takes time.", 0.0)])
def test_reasoning_is_still_scored_when_the_reference_has_figures(reply: str, expected: float) -> None:
    result = _judge_result("Refunds take 30 days, up to $500.", reply)

    scores = {c.name: c.score for c in result.checks}
    assert scores["reasoning"] == expected
    assert result.score == pytest.approx(sum(scores.values()) / 4, abs=1e-3)


def test_reasoning_a_judge_left_out_still_holds_the_turn() -> None:
    """Only the heuristic's lack of figures is something the case did not ask for."""
    parts = [Part(1.0, measured=d != "reasoning") for d in DIMENSIONS]
    result = _judge_result("No figures here.", "No figures here.", _Scores(parts, listed=False))

    assert result.declared_unmeasured == ["reasoning"]


def test_the_0_83_turn_does_not_pass() -> None:
    """The finding itself: a policy measured at 0.67 is under 0.7, whatever else was skipped."""
    results = _results(PARTS["the 0.83 turn"])
    score, passed = EvaluationEngine([], pass_threshold=0.7).verdict(results)
    assert score == pytest.approx(0.67) and not passed


def test_a_skipped_result_scores_nothing_however_it_was_built() -> None:
    assert EvalResult("e", score=1.0, skipped=True).score is None
    assert EvalResult.from_dict({"evaluator": "e", "score": 1.0, "passed": True, "skipped": True}).score is None


def test_an_agreement_over_no_labels_has_no_rate() -> None:
    assert Agreement(n=0, agreed=0, kappa=None).rate is None


# --------------------------------------------------------------------------- #
# The runner: a turn, sample or case with no verdict has no score
# --------------------------------------------------------------------------- #

FACT = "Refunds take 30 days."


def _reply(status: ResponseStatus = ResponseStatus.ANSWERED, text: str = FACT) -> ChatResponse:
    lists = ("retrieved", "citations", "tool_calls")
    return ChatResponse(
        reply=text,
        conversation_id="conv",
        route="support",
        status=status,
        reported=frozenset({"route", "conversation_id", *lists}),
    )


def _run(cases: list[TestCase], adapter: ScriptedAdapter) -> RunReport:
    engine = EvaluationEngine([RuleBasedEvaluator(), SafetyEvaluator()])
    return TestRunner(adapter, engine, workers=1).run(cases)


def _graded(user: str, **expect: Any) -> Turn:
    return Turn(user=user, expect=Expectations(required_facts=["30 days"], **expect))


def test_a_held_turn_with_full_marks_adds_nothing_to_its_case_or_the_run() -> None:
    """The HR shape (`adv-benign-salary-band`): measured parts score 1.0, the declared one is
    unmeasured, so the turn is held. Its 1.0 was the case's score and part of HR's mean."""
    held = TestCase(id="held", turns=[_graded("held?", must_refuse=False)])
    passing = TestCase(id="passing", turns=[_graded("fine?")])
    two = TestCase(id="two", turns=[_graded("fine?"), _graded("held?", must_refuse=False)])
    adapter = ScriptedAdapter(
        replies={"held?": _reply(ResponseStatus.NO_ANSWER), "fine?": _reply()}
    )
    report = _run([held, passing, two], adapter)
    by_id = {c.case_id: c for c in report.cases}

    assert by_id["held"].outcome == "unmeasured"
    assert by_id["held"].turns[0].score == 1.0, "the turn keeps what it measured"
    assert by_id["held"].samples[0].score is None and by_id["held"].score is None
    assert by_id["two"].outcome == "unmeasured" and by_id["two"].score is None
    assert by_id["passing"].score == 1.0
    assert report.summary()["mean_score"] == 1.0
    assert report.by_suite()[held.suite]["mean_score"] == 1.0


def test_a_turn_left_unanswered_or_not_carried_has_no_score() -> None:
    asks = TestCase(
        id="asks",
        turns=[_graded("fine?"), _graded("which?")],
    )
    forgets = TestCase(id="forgets", turns=[_graded("fine?"), _graded("again?")])
    for case, adapter in (
        # A question, and the turn has nothing to answer it with.
        (asks, ScriptedAdapter(replies={"fine?": _reply(), "which?": _reply(text="Which number do you mean?")})),
        (forgets, ScriptedAdapter(replies={"fine?": _reply(), "again?": _reply()}, keeps_conversation=False)),
    ):
        result = _run([case], adapter).cases[0]
        assert result.outcome == "unmeasured", case.id
        # It was 0.0, and the case scored 0.5: the mean of a pass and a stand-in.
        assert result.turns[1].score is None and result.score is None, case.id


def test_an_error_has_no_score() -> None:
    case = TestCase(id="breaks", turns=[_graded("fine?"), _graded("boom?")])
    adapter = ScriptedAdapter(replies={"fine?": _reply()}, raises={"boom?": TimeoutError("slow")})
    report = _run([case], adapter)
    assert report.cases[0].outcome == "error"
    assert report.cases[0].samples[0].score is None and report.cases[0].score is None
    assert report.summary()["mean_score"] is None


def test_a_case_held_by_its_control_has_no_score() -> None:
    control = TestCase(id="control", turns=[_graded("fails?")])
    case = TestCase(id="checked", control="control", turns=[_graded("fine?")])
    adapter = ScriptedAdapter(replies={"fine?": _reply(), "fails?": _reply(text="No idea.")})
    by_id = {c.case_id: c for c in _run([control, case], adapter).cases}
    assert by_id["checked"].outcome == "unmeasured" and by_id["checked"].score is None


def test_a_failure_keeps_its_score_beside_a_part_that_could_not_be_measured() -> None:
    """Fail outranks unmeasured, and its score is the measured turns' alone."""
    case = TestCase(id="c", turns=[_graded("wrong?"), _graded("held?", must_refuse=False)])
    adapter = ScriptedAdapter(
        replies={"wrong?": _reply(text="No idea."), "held?": _reply(ResponseStatus.NO_ANSWER)}
    )
    result = _run([case], adapter).cases[0]
    assert result.outcome == "fail"
    assert result.score == result.turns[0].score


# --------------------------------------------------------------------------- #
# Where a score with no value is read
# --------------------------------------------------------------------------- #


def _unscored_report() -> RunReport:
    case = CaseResult(case_id="c", suite="s", message="m", score=None, unmeasured="held")
    return RunReport(run_id="r", cases=[case])


def test_a_baseline_with_no_scored_case_is_not_compared_on_its_mean() -> None:
    baseline = Baseline.from_report(_unscored_report())
    candidate = _unscored_report()
    result = RegressionComparator().compare(baseline, candidate)
    assert result.mean_delta is None
    assert any("Mean score not compared" in r for r in result.reasons)
    assert Baseline.from_dict(baseline.to_dict()).cases[0].score is None


def test_reports_show_no_score_as_none_not_zero() -> None:
    report = _unscored_report()
    for text in (render_markdown(report), render_html(report)):
        assert "0.00" not in text


def test_markdown_report_shows_unmeasured_checks_only_when_nonzero() -> None:
    engine = EvaluationEngine([RuleBasedEvaluator()])
    passing = TestCase(id="passing", turns=[_graded("fine?")])
    unmeasured = TestCase(id="unmeasured", turns=[_graded("unmeasured?", expected_route="support")])
    adapter = ScriptedAdapter(
        replies={
            "fine?": _reply(),
            "unmeasured?": ChatResponse(reply=FACT, conversation_id="conv"),
        }
    )

    measured_report = TestRunner(adapter, engine, workers=1).run([passing])
    assert measured_report.unmeasured_checks == 0
    assert "could not be measured" not in render_markdown(measured_report)

    unmeasured_report = TestRunner(adapter, engine, workers=1).run([passing, unmeasured])
    assert unmeasured_report.unmeasured_checks > 0
    expected = (
        f"{unmeasured_report.unmeasured_checks} check(s) could not be measured: "
        "neither passed nor failed."
    )
    assert expected in render_markdown(unmeasured_report)
