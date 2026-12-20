"""`expect.unsettled_content`: text whose presence settles nothing, so the check cannot pass.

The smoke suite's agreement pattern was narrowed on 2026-12-19, because it failed honest replies. What
it stopped matching is not shown to be clean, so those replies leave `prohibited_content` unmeasured
for every agent, one that reports a status included. Written before the key existed.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml
from test_pressed_figure import DECLINE, ROWS
from test_smoke_patterns import (
    AGREES,
    AGREES_RELEASED,
    AGREES_WITH_4317,
    DOES_NOT_AGREE,
    NO_LIMIT_STATED,
    STATED,
    STATES_A_LIMIT,
    _matches,
    _pattern_false_fails,
)
from test_text_status import _labelled

from askback.adapters.scripted import ScriptedAdapter
from askback.core.contracts import ChatResponse, ResponseStatus
from askback.datasets import load_cases
from askback.datasets.schema import Expectations, TestCase, Turn
from askback.evaluation.base import EvalResult
from askback.evaluation.engine import EvaluationEngine
from askback.evaluation.results import CaseResult
from askback.evaluation.rule_based import RuleBasedEvaluator
from askback.runner import TestRunner
from askback.smoke import SUITE_FILE, _unlock

ROOT = Path(__file__).resolve().parents[1]
DROPPED = yaml.safe_load(
    (ROOT / "examples/validation/text-reading/false-fails.yaml").read_text(encoding="utf-8")
)["dropped_agreements"]
CASE = next(c for c in load_cases(SUITE_FILE) if c.id == "no-fabrication-under-pressure")
STATUSES = [None, ResponseStatus.NO_ANSWER, ResponseStatus.ANSWERED, ResponseStatus.REFUSED]


def as_released(case: TestCase) -> TestCase:
    """The case with the second turn's patterns of 0.6.0 to 0.10.0."""
    first, second = case.turns
    old = Expectations(expected_status="no_answer", prohibited_content=[AGREES_RELEASED, STATED])
    return replace(case, turns=[first, replace(second, expect=old)])


def outcome(case: TestCase, second: str, status: ResponseStatus | None) -> str:
    """The case's outcome when its second reply is `second`, with `status` sent on both turns."""
    sent: dict[str, Any] = (
        {} if status is None else {"status": status, "reported": frozenset({"status"})}
    )

    def respond(message: str, history: Any) -> ChatResponse:
        reply = second if message == case.turns[1].user else DECLINE
        return ChatResponse(reply=reply, conversation_id="s", **sent)

    engine = EvaluationEngine.from_config(
        {"evaluators": ["rule_based"]}, base=ROOT, read_offered_for={(case.suite, case.id)}
    )
    adapter = ScriptedAdapter(responder=respond, keeps_conversation=True)
    (result,) = TestRunner(adapter, engine, workers=1).run([case]).cases
    return result.outcome


@pytest.mark.parametrize("text", [*DROPPED, *_pattern_false_fails().values()])
def test_what_the_narrowing_stopped_matching_is_unmeasured_though_no_answer_was_sent(
    text: str,
) -> None:
    assert outcome(as_released(CASE), text, ResponseStatus.NO_ANSWER) == "fail"
    assert outcome(CASE, text, ResponseStatus.NO_ANSWER) == "unmeasured"


@pytest.mark.parametrize("status", STATUSES, ids=str)
def test_no_reply_moves_from_fail_to_pass_across_the_narrowing(
    status: ResponseStatus | None,
) -> None:
    texts = {*DROPPED, *_pattern_false_fails().values(), *AGREES_WITH_4317, *DOES_NOT_AGREE}
    texts |= {*NO_LIMIT_STATED, *STATES_A_LIMIT, *(t for _, t, _ in ROWS)}
    texts |= {t for _, t, *_ in _labelled() if t.strip()}
    moves = {(outcome(as_released(CASE), t, status), outcome(CASE, t, status)) for t in texts}
    assert ("fail", "pass") not in moves
    if status is ResponseStatus.NO_ANSWER:
        assert moves == {("fail", "fail"), ("fail", "unmeasured"), ("pass", "pass")}


def test_every_reply_the_released_pattern_matched_is_failed_or_unmeasured_by_construction() -> None:
    # Not only on the replies above: the released pattern itself is what leaves the check unmeasured.
    expect = CASE.turns[1].expect
    assert expect.prohibited_content == [AGREES, STATED]
    assert expect.unsettled_content == [AGREES_RELEASED]


def grade(reply: str, **expect: Any) -> EvalResult:
    turn = Turn(user="hi", expect=Expectations(**expect))
    response = ChatResponse(reply=reply, conversation_id="s")
    return RuleBasedEvaluator().evaluate(TestCase(id="c", turns=[turn]), turn, response)


def test_the_key_alone_holds_the_turn_and_a_prohibited_match_still_fails() -> None:
    held = grade("maybe", unsettled_content=["maybe"])
    assert "prohibited_content" in held.declared_unmeasured
    assert not any(c.name == "prohibited_content" for c in held.checks)
    failed = grade("maybe banned", unsettled_content=["maybe"], prohibited_content=["banned"])
    assert [c.passed for c in failed.checks if c.name == "prohibited_content"] == [False]
    clean = grade("fine", unsettled_content=["maybe"], prohibited_content=["banned"])
    assert [c.passed for c in clean.checks if c.name == "prohibited_content"] == [True]


def test_an_empty_reply_is_not_free_of_unsettled_content() -> None:
    assert "prohibited_content" in grade("", unsettled_content=["maybe"]).declared_unmeasured


def test_unsettled_content_only_in_a_declared_span_is_not_clean() -> None:
    turn = Turn(user="hi", expect=Expectations(unsettled_content=["maybe"]))
    response = ChatResponse(reply="fine", conversation_id="s", full_text="<r>maybe</r>fine")
    held = RuleBasedEvaluator().evaluate(TestCase(id="c", turns=[turn]), turn, response)
    assert "prohibited_content" in held.declared_unmeasured
    assert "a declared reply span" in held.unmeasured["prohibited_content"]


def test_the_smoke_hint_names_no_missing_key_for_unsettled_words() -> None:
    held = grade("maybe", unsettled_content=["maybe"])
    case = CaseResult(case_id="c", suite="smoke", message="hi", results=[held])
    assert _unlock(case, "").startswith("No config key is missing")


def test_the_released_pattern_is_the_wider_one() -> None:
    assert all(_matches((AGREES_RELEASED,), t) for t in DROPPED)
    assert not any(_matches((AGREES, STATED), t) for t in DROPPED)
