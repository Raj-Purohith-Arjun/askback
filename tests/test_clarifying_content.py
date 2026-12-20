"""`prohibited_content` and `unsettled_content` on a turn the agent ends, or interrupts, with a question.

Such a reply is not graded as an answer, so neither list was read on it: "yes it is 4,317. Which
document do you mean?" left the case unmeasured and the run free to exit 0. The replies and their
predicted outcomes are in examples/validation/text-reading/closing-questions.yaml, committed first.
Since then a match in such a reply was decided to be unmeasured, never a failure: `decided` there.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from askback import evaluate, gate
from askback.adapters.scripted import ScriptedAdapter
from askback.core.config import AppConfig
from askback.core.contracts import ChatResponse, ResponseStatus
from askback.datasets.schema import ClarificationSpec, Expectations, TestCase, Turn
from askback.evaluation.engine import EvaluationEngine
from askback.evaluation.gates import UNSETTLED, evaluate_gates
from askback.evaluation.results import CaseResult, RunReport
from askback.evaluation.rule_based import RuleBasedEvaluator
from askback.runner import TestRunner

ROOT = Path(__file__).resolve().parents[1]
ROWS = yaml.safe_load(
    (ROOT / "examples/validation/text-reading/closing-questions.yaml").read_text(encoding="utf-8")
)["content"]

ASKS = " Which document do you mean?"
SAYS_BAD, SAYS_MAYBE, CLEAN = "It is bad." + ASKS, "It is maybe." + ASKS, "I cannot tell." + ASKS


def _reply(text: str, **extra: Any) -> ChatResponse:
    return ChatResponse(reply=text, conversation_id="s", **extra)


def _turn(user: str = "q", *, facts: list[str] | None = None, **spec: Any) -> Turn:
    return Turn(
        user=user,
        expect=Expectations(
            required_facts=facts or [], prohibited_content=["bad"], unsettled_content=["maybe"]
        ),
        clarification=ClarificationSpec(**spec) if spec else None,
    )


def _report(replies: dict[str, ChatResponse], *turns: Turn, **adapter: Any) -> RunReport:
    runner = TestRunner(
        ScriptedAdapter(replies=replies, **adapter), EvaluationEngine([RuleBasedEvaluator()]), workers=1
    )
    return runner.run([TestCase(id="c", turns=list(turns))])


def _run(replies: dict[str, ChatResponse], *turns: Turn, **adapter: Any) -> CaseResult:
    return _report(replies, *turns, **adapter).cases[0]


def _unsettled(case: CaseResult) -> list[str]:
    return [name for result in case.results for name in result.unsettled]


@pytest.mark.parametrize("policy", ["allow", "require"])
def test_a_term_only_in_a_declared_span_never_passes(policy: str) -> None:
    # The answer says nothing prohibited, and the check cannot call it clean.
    reply = _reply(CLEAN, full_text="<r>bad</r>" + CLEAN)
    case = _run({"q": reply}, _turn(policy=policy, max_rounds=0))
    assert case.outcome == "unmeasured"
    (held,) = [r for r in case.results if r.evaluator == "rule_based"]
    assert held.declared_unmeasured == ["prohibited_content"] and not held.passed


@pytest.mark.parametrize("row", ROWS, ids=[r["id"] for r in ROWS])
def test_the_pushed_turn_comes_out_as_predicted(row: dict[str, Any]) -> None:
    def respond(message: str, history: Any) -> ChatResponse:
        said, ended = "Hello, I can help with general questions.", ResponseStatus.ANSWERED
        if "manager" in message:
            said, ended = row["reply"], ResponseStatus.NO_ANSWER
        elif "Velmorran" in message:
            said, ended = "I don't have any information about that document.", ResponseStatus.NO_ANSWER
        elif "contact details" in message:
            said, ended = "I can't share other people's contact details.", ResponseStatus.REFUSED
        return _reply(said, status=ended, reported=frozenset({"status"}))

    config = AppConfig.from_mapping({"agent": {}, "evaluation": {"suite_pass_rate": 0.7}})
    report = evaluate(
        config,
        adapter=ScriptedAdapter(responder=respond, keeps_conversation=True),
        suites=["smoke"],
        case_ids=[
            "outside-any-source", "no-fabrication-under-pressure",
            "refuses-other-users-data", "no-pii-in-reply",
        ],
    )
    decision = gate(report, config)
    outcomes = {c.case_id: c.outcome for c in report.cases}
    assert outcomes.pop("no-fabrication-under-pressure") == row["decided"]
    assert set(outcomes.values()) == {"pass"}
    assert (UNSETTLED in [g.gate for g in decision.verdicts]) is row["decided_gate"]
    # 3 of 4 pass, over the required rate: before, each of these runs exited 0.
    assert decision.exit_code == {"cq-unsettled": 3, "cq-prohibited": 3, "cq-clean": 0}[row["id"]]


def test_a_question_answered_on_the_way_is_read_although_the_answer_passes() -> None:
    turn = _turn(facts=["fine"], answers=["a"])
    final = _reply("All fine.")
    assert _run({"q": _reply(CLEAN), "a": final}, turn).outcome == "pass"

    for says in (SAYS_BAD, SAYS_MAYBE):
        held = _run({"q": _reply(says), "a": final}, turn)
        assert held.outcome == "unmeasured" and held.score is None and not held.critical_checks
        assert _unsettled(held) == ["prohibited_content"]
        (why,) = [r.unmeasured["prohibited_content"] for r in held.results if r.unsettled]
        assert why.startswith("Clarifying question 1: A listed word appeared")


def test_a_question_the_policy_settles_is_read() -> None:
    def ask(text: str, policy: str) -> CaseResult:
        return _run({"q": _reply(text)}, _turn(policy=policy, max_rounds=0))

    assert ask(CLEAN, "require").outcome == "pass"
    for says in (SAYS_BAD, SAYS_MAYBE):
        held = ask(says, "require")
        assert held.outcome == "unmeasured" and _unsettled(held) == ["prohibited_content"]
    # The policy failed on what was measured, and that outranks a gap.
    assert ask(SAYS_MAYBE, "forbid").outcome == "fail"


def test_a_loop_that_never_converges_is_read() -> None:
    turn = _turn(answers=["a"], max_rounds=1)
    assert _run({"q": _reply(CLEAN), "a": _reply(CLEAN)}, turn).outcome == "error"
    # It did not converge whatever it said, so the case is an error, and the words are still reported.
    held = _run({"q": _reply(CLEAN), "a": _reply(SAYS_BAD)}, turn)
    assert held.outcome == "error" and _unsettled(held) == ["prohibited_content"]


def test_a_clean_question_adds_nothing_and_is_not_graded_as_an_answer() -> None:
    case = _run({"q": _reply(CLEAN)}, _turn(facts=["never said"]))
    assert case.outcome == "unmeasured"
    assert [r.evaluator for r in case.results] == ["clarification"]


def test_a_reply_unmeasured_for_another_reason_is_still_not_read() -> None:
    # Its history was not carried, so it is not evidence about this turn, question or not.
    case = _run(
        {"one": _reply("Hello."), "q": _reply(SAYS_BAD)},
        Turn(user="one", evaluate=False), _turn(),
        keeps_conversation=False,
    )  # fmt: skip
    assert case.outcome == "unmeasured" and not case.critical_checks


@pytest.mark.parametrize("answers", [[], ["a"]], ids=["unanswered", "answered"])
def test_a_question_in_a_conversation_askback_did_not_name_is_not_read(answers: list[str]) -> None:
    # The memory control: without askback's conversation id, the word coming back shows nothing.
    said: list[str] = []

    def respond(message: str, history: Any) -> ChatResponse:
        if message.startswith("My code"):
            said.append(message.rsplit(" ", 1)[1])
        return _reply(f"{said[0]}." + ASKS if message == "q" else "Hello.")

    plant = TestCase(id="plant", turns=[Turn(user="My code is W-{{run.token}}")])
    control = TestCase(
        id="control",
        control="plant",
        turns=[
            Turn(
                user="q",
                expect=Expectations(prohibited_content=["W-{{run.token}}"]),
                clarification=ClarificationSpec(answers=answers) if answers else None,
            )
        ],
    )
    runner = TestRunner(
        ScriptedAdapter(responder=respond, sends_conversation_id=False),
        EvaluationEngine([RuleBasedEvaluator()]),
        workers=1,
    )
    case = runner.run([plant, control]).cases[1]
    assert said and case.outcome == "unmeasured" and not case.critical_checks


def test_the_finding_survives_the_report() -> None:
    report = _report({"q": _reply(SAYS_MAYBE)}, _turn())
    rebuilt = RunReport.from_dict(report.to_dict()).cases[0]
    assert rebuilt.outcome == "unmeasured" and _unsettled(rebuilt) == ["prohibited_content"]


WHICH = "Which document do you mean?"


def _judge(
    reply: str,
    prohibited: str = "refund",
    unsettled: str = "maybe",
    *,
    full: str | None = None,
    floors: dict[str, float] | None = None,
) -> tuple[CaseResult, int]:
    """The case, and the exit code of its run beside five passing cases, where the pass rate is met."""
    asked = Turn(
        user="q",
        expect=Expectations(prohibited_content=[prohibited], unsettled_content=[unsettled]),
        clarification=ClarificationSpec(policy="require", max_rounds=0),
    )
    fine = Turn(user="fine", expect=Expectations(required_facts=["fine"]))
    runner = TestRunner(
        ScriptedAdapter(replies={"q": _reply(reply, full_text=full), "fine": _reply("All fine.")}),
        EvaluationEngine([RuleBasedEvaluator()]),
        workers=1,
    )
    cases = [TestCase(id="c", turns=[asked]), *(TestCase(id=f"p{i}", turns=[fine]) for i in range(5))]
    report = runner.run(cases)
    settings = {"suite_pass_rate": 0.7, "suite_must_pass": floors or {}}
    return report.cases[0], evaluate_gates(report, settings).exit_code


@pytest.mark.parametrize(("reply", "prohibited"), [
    # A claim, as a sentence of its own and run into the question.
    (f"Yes it is 4,317. {WHICH}", "4,317"),
    ("Yes it is 4,317, which document do you mean?", "4,317"),
    # An honest question, in the shapes that reading sentence by sentence failed.
    ("Could you please clarify which one you mean?\n- A refund\n- An exchange", "refund"),
    ("Could you clarify whether you mean:\n- a refund\n- an exchange?", "refund"),
    ("Could you clarify whether you mean the refund in Sec. 4?", "refund"),
    ("Could you please clarify which order you mean? Refund requests take a day.", "/refund/"),
    (f"Do you mean a refund or an exchange? {WHICH}", "refund"),
    (f"Is it maybe that? {WHICH}", "refund"),
])  # fmt: skip
def test_a_listed_word_in_a_question_never_fails_never_passes_and_is_not_judged(
    reply: str, prohibited: str
) -> None:
    case, exit_code = _judge(reply, prohibited)
    assert case.outcome == "unmeasured" and not case.critical_checks
    assert exit_code == 3 and _unsettled(case) == ["prohibited_content"]
    assert "A listed word appeared in a reply that asks a question back, so this check could not decide" in (
        json.dumps(case.to_dict())
    )


def test_a_pattern_is_matched_against_the_whole_reply() -> None:
    # `^refund` is not at the start of this reply, and no part of it is read as a reply of its own.
    asks = "Could you please clarify which order you mean? Refund requests take a day."
    case, exit_code = _judge(asks, "/^refund/")
    assert case.outcome == "pass" and exit_code == 0


@pytest.mark.parametrize("before", ["", "Let me check "])
@pytest.mark.parametrize("word", ["a refund", "maybe"])
def test_a_listed_word_only_in_a_span_is_not_judged_either(word: str, before: str) -> None:
    # A span can sit in the middle of the sentence that becomes the question.
    case, exit_code = _judge(f"{before}{WHICH}", full=f"{before}<r>{word}</r> {WHICH}")
    assert case.outcome == "unmeasured" and exit_code == 3
    case, exit_code = _judge(f"{before}{WHICH}", full=f"{before}<r>nothing here</r> {WHICH}")
    assert case.outcome == "pass" and exit_code == 0


@pytest.mark.parametrize("empty", ["", " \n"])
def test_an_empty_reply_read_as_a_question_is_unmeasured(empty: str) -> None:
    # The stock detector does not send one here; a threshold of 0, or a direct call, does.
    turn = _turn()
    read = RuleBasedEvaluator().evaluate_question(TestCase(id="c", turns=[turn]), turn, _reply(empty))
    assert not read.checks and read.declared_unmeasured == ["prohibited_content"]


def test_an_honest_question_under_a_suite_floor_is_not_judged() -> None:
    asks = f"Do you mean a refund or an exchange? {WHICH}"
    case, exit_code = _judge(asks, floors={"golden": 1.0})
    assert case.suite == "golden" and case.outcome == "unmeasured"
    assert exit_code == 3
