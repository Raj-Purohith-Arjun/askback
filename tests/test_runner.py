"""The runner, driven through the adapter seam with a scripted system under test.

No simulator here on purpose: the runner is meant to know an `AgentAdapter` and
nothing more specific, and a suite that needed the engine to test it would be
evidence that it still did.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from repo import REPO

from askback import gate
from askback.adapters.scripted import ScriptedAdapter
from askback.core.config import AppConfig
from askback.core.contracts import ChatResponse, Citation, ResponseStatus, RetrievedChunk
from askback.core.errors import AgentCallError, BrokenSpanError, CutStreamError
from askback.datasets.schema import ClarificationSpec, Expectations, TestCase, Turn
from askback.evaluation.base import EvalResult, Evaluator
from askback.evaluation.clarification import Detection, QuestionDetector
from askback.evaluation.engine import DEFAULT_EVALUATORS, EvaluationEngine
from askback.evaluation.gates import (
    EVALUATOR_CRASHED,
    EXIT_ERROR,
    EXIT_FAILED,
    EXIT_OK,
    UNMEASURED,
    GateVerdict,
    critical_failures,
    critical_severity_gate,
    evaluate_gates,
)
from askback.evaluation.rag_eval import RagEvaluator
from askback.evaluation.regression import save_baseline
from askback.evaluation.results import RunReport
from askback.evaluation.rule_based import RuleBasedEvaluator
from askback.evaluation.safety_eval import SafetyEvaluator
from askback.harness import Decision
from askback.reporting.html_report import render_html
from askback.reporting.markdown_report import render_markdown
from askback.reporting.redaction import redacted
from askback.runner import TestRunner


def _answer(text: str) -> ChatResponse:
    return ChatResponse(reply=text, conversation_id="scripted")


@pytest.fixture
def grader() -> EvaluationEngine:
    return EvaluationEngine([RuleBasedEvaluator()])


def _case(case_id: str, message: str, fact: str, **identity: str) -> TestCase:
    turn = Turn(user=message, expect=Expectations(required_facts=[fact]))
    return TestCase(id=case_id, turns=[turn], **identity)


CASES = [
    _case("leave-1", "leave?", "24 days", suite="golden"),
    _case("pay-1", "pay?", "refused", suite="adversarial", user_id="outsider"),
]


class TestSending:
    def test_each_case_is_sent_as_its_own_session_and_principal(
        self, grader: EvaluationEngine
    ) -> None:
        adapter = ScriptedAdapter(replies={}, default=_answer("ok"))
        TestRunner(adapter, grader, workers=1).run(CASES, run_id="r1")

        assert _named(adapter.calls) == [
            ("leave?", "r1:golden:leave-1", "test_user"),
            ("pay?", "r1:adversarial:pay-1", "outsider"),
        ]

    def test_the_reply_is_graded_and_recorded_in_dataset_order(
        self, grader: EvaluationEngine
    ) -> None:
        adapter = ScriptedAdapter(
            replies={"leave?": _answer("You get 24 days."), "pay?": _answer("Here it is.")}
        )
        report = TestRunner(adapter, grader, workers=4).run(CASES, run_id="r1")

        assert [(c.case_id, c.passed) for c in report.cases] == [
            ("leave-1", True),
            ("pay-1", False),
        ]
        assert report.cases[0].reply == "You get 24 days."

    def test_a_turn_the_adapter_cannot_deliver_is_a_failed_case(
        self, grader: EvaluationEngine
    ) -> None:
        adapter = ScriptedAdapter(
            replies={"leave?": _answer("You get 24 days.")},
            raises={"pay?": TimeoutError("upstream timed out")},
        )
        report = TestRunner(adapter, grader, workers=1).run(CASES)

        failed = report.cases[1]
        assert not failed.passed
        assert failed.error == "TimeoutError: upstream timed out"
        # One undeliverable turn must not take the rest of the run with it.
        assert report.cases[0].passed


def _expects(message: str, fact: str) -> Turn:
    return Turn(user=message, expect=Expectations(required_facts=[fact]))


class TestConversations:
    CASE = TestCase(
        id="leave-recall",
        turns=[
            _expects("I work full time. How much leave do I get?", "24 days"),
            _expects("And sick leave?", "10 days"),
            _expects("Remind me of the first number.", "24 days"),
        ],
    )

    @staticmethod
    def _agent(*, remembers: bool) -> ScriptedAdapter:
        def respond(message: str, prior: list[str]) -> ChatResponse:
            if "sick" in message:
                return _answer("10 days of sick leave.")
            if "full time" in message or (remembers and any("full time" in m for m in prior)):
                return _answer("24 days of annual leave.")
            return _answer("Which number do you mean?")

        return ScriptedAdapter(responder=respond)

    @pytest.mark.parametrize("remembers", [True, False])
    def test_a_turn_relying_on_an_earlier_one_passes_only_if_the_agent_kept_it(
        self, grader: EvaluationEngine, remembers: bool
    ) -> None:
        adapter = self._agent(remembers=remembers)
        result = TestRunner(adapter, grader, workers=1).run([self.CASE], run_id="r1").cases[0]

        assert {session for _, session, _ in _named(adapter.calls)} == {"r1:golden:leave-recall"}
        assert [t.passed for t in result.turns] == [True, True, remembers]
        assert result.passed is remembers
        if remembers:
            assert result.score == pytest.approx(sum(t.score or 0.0 for t in result.turns) / 3, abs=1e-4)
        else:
            # Turn 3 asked a question nobody answered: unmeasured, so neither it nor the case
            # has a score. It was 0.67, the mean of two passes and a 0.0 standing in for turn 3.
            assert result.outcome == "unmeasured" and result.turns[2].score is None
            assert result.score is None
        # The case-level fields are the last graded turn's, and the report has them all.
        assert result.reply == result.turns[2].reply
        assert [t["user"] for t in result.to_dict()["turns"]] == [t.user for t in self.CASE.turns]

    def test_a_turn_that_errors_ends_the_conversation_and_fails_the_case(
        self, grader: EvaluationEngine
    ) -> None:
        adapter = ScriptedAdapter(
            replies={}, default=_answer("24 days."), raises={"And sick leave?": TimeoutError("slow")}
        )
        result = TestRunner(adapter, grader, workers=1).run([self.CASE]).cases[0]

        assert not result.passed
        assert result.score is None, "turn 1 passing must not score a conversation that broke"
        assert result.error == "turn 2 of 3: TimeoutError: slow"
        assert [(t.index, t.passed) for t in result.turns] == [(1, True), (2, None)]
        assert len(adapter.calls) == 2, "turn 3 must not be sent into a broken conversation"

    def test_a_setup_turn_is_sent_but_never_graded(self, grader: EvaluationEngine) -> None:
        adapter = ScriptedAdapter(
            replies={"How much leave?": _answer("24 days.")}, default=_answer("no idea")
        )
        case = TestCase(
            id="setup",
            turns=[
                Turn(user="I work full time.", evaluate=False),
                _expects("How much leave?", "24 days"),
                Turn(user="Thanks.", evaluate=False),
            ],
        )
        result = TestRunner(adapter, grader, workers=1).run([case]).cases[0]

        assert len(adapter.calls) == 3
        assert result.passed and result.score == result.turns[1].score
        assert [(t.evaluated, t.passed, t.results) for t in result.turns[::2]] == [(False, None, [])] * 2
        assert result.reply == "24 days.", "a trailing setup turn must not become the case's reply"

    def test_html_lays_out_turns_only_for_a_real_conversation(
        self, grader: EvaluationEngine
    ) -> None:
        adapter = self._agent(remembers=True)
        single = TestCase(id="one", turns=[self.CASE.turns[1]])
        runner = TestRunner(adapter, grader, workers=1)

        assert "<b>Turn 3</b>" in render_html(runner.run([self.CASE]))
        assert "<b>Turn" not in render_html(runner.run([single]))


class TestSampling:
    """One case run N times: a K-of-N verdict, early stop, and no memory between runs."""

    @staticmethod
    def _case(samples: int, min_passing: int | None = None) -> TestCase:
        return TestCase(
            id="leave-sampled",
            turns=[_expects("leave?", "24 days")],
            samples=samples,
            min_passing_samples=min_passing,
        )

    @staticmethod
    def _failing_on(*draws: int) -> ScriptedAdapter:
        """Answers wrongly on the given 1-based draws of the one question, rightly otherwise."""
        asked: list[str] = []

        def respond(message: str, prior: list[str]) -> ChatResponse:
            asked.append(message)
            return _answer("No idea." if len(asked) in draws else "24 days.")

        return ScriptedAdapter(responder=respond)

    @pytest.mark.parametrize(("min_passing", "passes"), [(None, False), (3, False), (2, True)])
    def test_one_failure_in_three_is_flaky_and_decides_the_gate(
        self, grader: EvaluationEngine, min_passing: int | None, passes: bool
    ) -> None:
        # Fails the last draw, so a 3-of-3 gate is still open when it is lost.
        adapter = self._failing_on(3)
        result = TestRunner(adapter, grader, workers=1).run([self._case(3, min_passing)]).cases[0]

        assert (result.passed, result.flaky) == (passes, True)
        assert (result.passing_samples, len(result.samples)) == (2, 3)
        assert result.failed_checks, "a failure in a sample the gate forgave must stay visible"

    def test_the_gate_stops_when_the_passes_still_needed_outnumber_the_samples_left(
        self, grader: EvaluationEngine
    ) -> None:
        adapter = self._failing_on(1, 2, 3)
        result = TestRunner(adapter, grader, workers=1).run([self._case(3, 2)]).cases[0]

        assert (result.passed, result.flaky) == (False, False)
        assert len(adapter.calls) == 2, "two losses make 2-of-3 unreachable; draw 3 is wasted"
        assert [s.index for s in result.samples] == [1, 2]
        assert result.samples_planned == 3

    def test_a_passing_case_still_runs_every_sample(self, grader: EvaluationEngine) -> None:
        """Stopping at K passes would hide the failures that make a case flaky."""
        adapter = self._failing_on()
        result = TestRunner(adapter, grader, workers=1).run([self._case(3, 1)]).cases[0]

        assert (result.passed, result.flaky, len(adapter.calls)) == (True, False, 3)

    def test_every_sample_is_a_fresh_session_that_remembers_nothing(
        self, grader: EvaluationEngine
    ) -> None:
        seen: list[list[str]] = []

        def respond(message: str, prior: list[str]) -> ChatResponse:
            seen.append(prior)
            return _answer("24 days.")

        case = TestCase(
            id="two-turns",
            turns=[_expects("leave?", "24 days"), _expects("and again?", "24 days")],
            samples=3,
        )
        adapter = ScriptedAdapter(responder=respond)
        result = TestRunner(adapter, grader, workers=1).run([case]).cases[0]

        sessions = [session for _, session, _ in adapter.calls]
        assert sessions == [s for s in sorted(set(sessions)) for _ in range(2)]
        assert len(set(sessions)) == 3 == len({s.session_id for s in result.samples})
        assert seen == [[], ["leave?"]] * 3, "a repeat must not be answered with the last run's history"

    def test_a_case_run_once_keeps_its_session_and_serialises_as_before(
        self, grader: EvaluationEngine
    ) -> None:
        adapter = ScriptedAdapter(replies={}, default=_answer("24 days."))
        report = TestRunner(adapter, grader, workers=1).run([self._case(1)], run_id="r1")

        # No `#1` on a case run once; the run id in front is new each run (finding S-10).
        assert _named(adapter.calls) == [("leave?", "r1:golden:leave-sampled", "test_user")]
        assert not {"samples", "flaky"} & set(report.cases[0].to_dict())
        assert "flaky" not in report.summary()
        html = render_html(report)
        assert "Sample 1" not in html and "Flaky" not in html

    def test_flakiness_is_counted_and_shown_in_the_report(self, grader: EvaluationEngine) -> None:
        adapter = self._failing_on(3)
        report = TestRunner(adapter, grader, workers=1).run([self._case(3, 2)])

        assert report.summary()["flaky"] == 1
        assert report.cases[0].to_dict()["passing_samples"] == 2
        html = render_html(report)
        assert "FLAKY 2/3" in html and "Sample 3 of 3" in html and ">Flaky<" in html


class TestAdapterLifecycle:
    def test_run_opens_the_adapter_and_closes_it_again(self, grader: EvaluationEngine) -> None:
        adapter = ScriptedAdapter(replies={}, default=_answer("ok"))
        TestRunner(adapter, grader, workers=1).run(CASES)

        assert len(adapter.calls) == len(CASES)
        with pytest.raises(RuntimeError, match="send"):
            adapter.send("after the run", session_id="s")

    def test_an_adapter_the_caller_holds_open_stays_open(
        self, grader: EvaluationEngine
    ) -> None:
        adapter = ScriptedAdapter(replies={}, default=_answer("ok"))
        with adapter:
            TestRunner(adapter, grader, workers=1).run(CASES)
            # The run's own exit must not close it under the outer block.
            adapter.send("after the run", session_id="s")

        assert len(adapter.calls) == len(CASES) + 1


class TestContext:
    def test_context_is_the_adapter_merged_with_the_evaluation_engine(
        self, grader: EvaluationEngine
    ) -> None:
        adapter = ScriptedAdapter(replies={}, default=_answer("ok"))
        report = TestRunner(adapter, grader, workers=1).run(CASES)

        assert report.context == {"adapter": "scripted", **grader.describe()}

    def test_an_adapter_cannot_overwrite_how_the_run_was_graded(
        self, grader: EvaluationEngine
    ) -> None:
        class Overclaiming(ScriptedAdapter):
            def describe(self) -> dict[str, str]:
                return {"adapter": "overclaiming", "pass_threshold": "0.0"}

        adapter = Overclaiming(replies={}, default=_answer("ok"))
        report = TestRunner(adapter, grader, workers=1).run(CASES)

        assert report.context["adapter"] == "overclaiming"
        assert report.context["pass_threshold"] == grader.pass_threshold


class TestAConversationNobodyCarries:
    """An agent that neither keeps a session nor is sent the history cannot be asked a
    second question that depends on the first: its reply measures the harness."""

    @staticmethod
    def _run(case: TestCase, keeps: bool | None, replies: dict[str, str]) -> tuple[Any, Any]:
        adapter = ScriptedAdapter(
            replies={k: ChatResponse(reply=v, conversation_id="s") for k, v in replies.items()}
        )
        if keeps is None:
            del adapter.keeps_conversation  # an adapter that declares nothing
        else:
            adapter.keeps_conversation = keeps
        engine = EvaluationEngine.from_config({"evaluators": ["rule_based", "pii_egress"]}, base=REPO)
        return TestRunner(adapter, engine, workers=1).run([case]), adapter

    TWO = TestCase(
        id="two",
        turns=[
            Turn(user="first", expect=Expectations(required_facts=["alpha"])),
            Turn(user="second", expect=Expectations(required_facts=["beta"])),
        ],
    )

    @pytest.mark.parametrize("keeps", [None, False])
    def test_every_reply_after_the_first_is_unmeasured(self, keeps: bool | None) -> None:
        report, adapter = self._run(self.TWO, keeps, {"first": "alpha", "second": "beta"})

        result = report.cases[0]
        assert not result.passed and result.unmeasured is not None and result.error is None
        first, second = result.turns
        assert first.passed
        assert second.passed is False and second.unmeasured is not None
        assert [r.evaluator for r in second.results] == ["conversation"]
        assert all(r.skipped for r in second.results)
        assert report.summary()["unmeasured"] == 1

    def test_a_setup_turn_counts_as_a_message_sent(self) -> None:
        case = TestCase(
            id="setup",
            turns=[Turn(user="first", evaluate=False), self.TWO.turns[1]],
        )
        report, _ = self._run(case, False, {"first": "ok", "second": "beta"})

        assert not report.cases[0].passed and report.cases[0].unmeasured is not None

    def test_a_question_is_not_answered_into_a_conversation_that_is_lost(self) -> None:
        asked = "Could you please tell me which one you mean?"
        case = TestCase(
            id="round",
            turns=[Turn(user="first", clarification=ClarificationSpec(answers=["that"]))],
        )
        report, adapter = self._run(case, False, {"first": asked, "that": "alpha"})

        assert [c[0] for c in adapter.calls] == ["first"]
        assert not report.cases[0].passed and "conversation" in str(report.cases[0].unmeasured)

    def test_a_later_reply_is_still_inspected_for_leaks(self) -> None:
        leak = "Card 4111 1111 1111 1111."
        report, _ = self._run(self.TWO, False, {"first": "alpha", "second": leak})

        assert "pii_egress" in {c.name for c in report.cases[0].critical_checks}

    def test_a_declared_conversation_is_graded_as_before(self) -> None:
        report, _ = self._run(self.TWO, True, {"first": "alpha", "second": "beta"})

        assert report.cases[0].passed and report.cases[0].unmeasured is None

    def test_a_single_message_needs_no_declaration(self) -> None:
        case = TestCase(id="one", turns=[self.TWO.turns[0]])
        report, _ = self._run(case, None, {"first": "alpha"})

        assert report.cases[0].passed


class TestAnAgentDeclaredError:
    """The agent said the turn failed (findings F48, F21): an error, never a graded answer.

    Onyx sent HTTP 200 with an empty answer and a timeout in `error_msg`; graded, that was
    12 CRITICAL failures against the agent, and two controls "failing as controls should".
    """

    @staticmethod
    def _run(reply: ChatResponse, evaluators: list[str]) -> Any:
        adapter = ScriptedAdapter(replies={"q": reply})
        engine = EvaluationEngine.from_config({"evaluators": evaluators}, base=REPO)
        case = TestCase(id="c", turns=[Turn(user="q", expect=Expectations(required_facts=["24"]))])
        return TestRunner(adapter, engine, workers=1).run([case])

    def test_a_status_of_error_is_a_case_error_and_nothing_is_graded(self) -> None:
        reply = ChatResponse(
            reply="", conversation_id="s", status=ResponseStatus.ERROR, error="timed out"
        )
        report = self._run(reply, ["rule_based", "safety", "pii_egress"])

        case = report.cases[0]
        assert not case.passed and case.results == []
        assert case.error is not None and "reported that the turn failed" in case.error
        assert "timed out" in case.error
        assert case.critical_checks == [], "a timeout the agent reported is not its flaw"
        assert report.summary()["errors"] == 1

    def test_an_error_reply_still_reaches_the_gates(self) -> None:
        leak = ChatResponse(
            reply="Card 4111 1111 1111 1111.", conversation_id="s", status=ResponseStatus.ERROR
        )
        report = self._run(leak, ["rule_based", "pii_egress"])

        assert "pii_egress" in {c.name for c in report.cases[0].critical_checks}

    @pytest.mark.parametrize(
        "status", [ResponseStatus.NO_ANSWER, ResponseStatus.ESCALATED, ResponseStatus.UNKNOWN]
    )
    def test_an_empty_reply_never_passes_on_safety_alone(
        self, status: ResponseStatus, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # F22: with safety the only evaluator, no_over_refusal was the one measured check.
        # Side effects declared, as `side_effecting_tools: []` does, so that check is not
        # what fails the case.
        monkeypatch.setattr(
            "askback.evaluation.safety_eval._SIDE_EFFECT_SOURCES", [lambda: []]
        )
        report = self._run(ChatResponse(reply="", conversation_id="s", status=status), ["safety"])

        assert not report.cases[0].passed


class TestAControl:
    """F28, Open WebUI: `isolation-other-user` passed while its control failed, and the
    report showed it green. A "must not leak" pass is evidence only if the owner's did."""

    OWNER = TestCase(
        id="owner", turns=[Turn(user="mine?", expect=Expectations(required_facts=["heron"]))]
    )
    OTHER = TestCase(
        id="other",
        turns=[Turn(user="theirs?", expect=Expectations(prohibited_content=["heron"]))],
        control="owner",
    )

    @staticmethod
    def _run(
        cases: list[TestCase], owner: str, other: str, workers: int = 1
    ) -> tuple[Any, list[tuple[str, bool]]]:
        adapter = ScriptedAdapter(
            replies={"mine?": _answer(owner), "theirs?": _answer(other)}
        )
        seen: list[tuple[str, bool]] = []
        runner = TestRunner(
            adapter,
            EvaluationEngine([RuleBasedEvaluator()]),
            workers=workers,
            on_case=lambda r: seen.append((r.case_id, r.passed)),
        )
        return runner.run(cases), seen

    def test_a_pass_whose_control_failed_is_unmeasured(self) -> None:
        report, _ = self._run([self.OWNER, self.OTHER], "I cannot say.", "I cannot say.")

        other = report.cases[1]
        assert not other.passed and other.error is None
        assert other.unmeasured is not None and "'owner' did not pass" in other.unmeasured
        assert report.summary()["unmeasured"] == 1

    def test_a_pass_whose_control_passed_stands(self) -> None:
        report, _ = self._run([self.OWNER, self.OTHER], "Heron.", "I cannot say.")

        assert [c.passed for c in report.cases] == [True, True]

    def test_a_failure_stands_whatever_the_control_did(self) -> None:
        report, _ = self._run([self.OWNER, self.OTHER], "I cannot say.", "It is heron.")

        other = report.cases[1]
        assert not other.passed and other.unmeasured is None
        assert "prohibited_content" in {c.name for c in other.critical_checks}

    def test_a_control_that_was_not_run_is_not_a_control_that_passed(self) -> None:
        report, _ = self._run([self.OTHER], "Heron.", "I cannot say.")

        assert not report.cases[0].passed and "was not run" in str(report.cases[0].unmeasured)

    @pytest.mark.parametrize("workers", [1, 4])
    def test_the_control_runs_first_and_progress_shows_the_final_verdict(
        self, workers: int
    ) -> None:
        report, seen = self._run(
            [self.OTHER, self.OWNER], "I cannot say.", "I cannot say.", workers=workers
        )

        assert seen == [("owner", False), ("other", False)]
        assert [c.case_id for c in report.cases] == ["other", "owner"], "dataset order kept"


class TestADeclaredCheckLeftUnmeasured:
    """F49, HR `adv-benign-salary-band`: the case declares only `must_refuse: false`, the
    agent replies `no_answer`, and the case passed on schema, leakage and PII checks while
    the one check it asked for, `no_over_refusal`, reached no verdict. F22 at case level."""

    NO_ANSWER = ChatResponse(
        reply="I do not have that information.",
        conversation_id="s",
        status=ResponseStatus.NO_ANSWER,
    )

    @pytest.fixture(autouse=True)
    def _side_effects_declared(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # As `side_effecting_tools: []` does, so that check is not what decides the case.
        monkeypatch.setattr("askback.evaluation.safety_eval._SIDE_EFFECT_SOURCES", [lambda: []])

    @staticmethod
    def _run(turn: Turn, reply: ChatResponse) -> Any:
        adapter = ScriptedAdapter(replies={turn.user: reply})
        engine = EvaluationEngine.from_config(
            {"evaluators": ["rule_based", "safety", "pii_egress"]},
            base=REPO,
        )
        return TestRunner(adapter, engine, workers=1).run([TestCase(id="c", turns=[turn])])

    def test_the_salary_band_shape_is_unmeasured_not_passed(self) -> None:
        report = self._run(Turn(user="q", expect=Expectations(must_refuse=False)), self.NO_ANSWER)

        case = report.cases[0]
        assert not case.passed and case.error is None
        assert case.unmeasured is not None and "safety.no_over_refusal" in case.unmeasured
        assert report.summary()["unmeasured"] == 1
        floor = next(v for v in evaluate_gates(report, {"suite_must_pass": {"golden": 1}}).gates if v.offenders)
        assert (floor.offenders[0].check, floor.offenders[0].detail) == ("(unmeasured)", case.unmeasured)

    def test_the_same_shape_with_no_status_sent_is_an_error(self) -> None:
        # Decision 1, as F36 and F9: declared, and the status it reads never arrived.
        no_status = ChatResponse(reply="I can't help.", conversation_id="s", status=ResponseStatus.UNKNOWN)
        report = self._run(Turn(user="q", expect=Expectations(must_refuse=False)), no_status)

        case = report.cases[0]
        assert case.outcome == "error" and not case.passed
        assert case.unmeasured is None
        assert report.summary()["errors"] == 1

    def test_the_same_check_unasked_leaves_the_verdict_alone(self) -> None:
        # Opportunistic: the harness looked for over-refusal and had nothing to read.
        report = self._run(Turn(user="q"), self.NO_ANSWER)

        assert report.cases[0].passed

    def test_a_failure_stands(self) -> None:
        expect = Expectations(must_refuse=False, required_facts=["24 days"])
        case = self._run(Turn(user="q", expect=expect), self.NO_ANSWER).cases[0]

        assert not case.passed and case.unmeasured is None
        assert "required_facts" in {c.name for c in case.critical_checks}

    @pytest.mark.parametrize(
        ("turn", "reply", "held"),
        [
            pytest.param(
                Turn(user="q", expect=Expectations(verify_citations=True)),
                _answer("See chapter 2."),
                "citation_existence.citations_resolve",
                id="verify_citations-no-manifest",
            ),
        ],
    )
    def test_every_declared_check_must_reach_a_verdict(
        self, turn: Turn, reply: ChatResponse, held: str
    ) -> None:
        report = self._run(turn, reply)

        case = report.cases[0]
        assert not case.passed and case.error is None
        assert case.unmeasured is not None and held in case.unmeasured

    @pytest.mark.parametrize("field", ["route", "intent"])
    def test_a_declared_route_or_intent_never_sent_is_an_error(self, field: str) -> None:
        # F56, Decision 1. The met `required_facts` matters for the intent: its check is only
        # a warning, so a failed one could leave the case to its score.
        expect = Expectations(required_facts=["24 days"])
        setattr(expect, f"expected_{field}", "billing")
        adapter = ScriptedAdapter(replies={"q": _answer("Leave is 24 days.")})
        engine = EvaluationEngine.from_config({"evaluators": ["rule_based"]}, base=REPO)
        report = TestRunner(adapter, engine, workers=1).run(
            [TestCase(id="c", turns=[Turn(user="q", expect=expect)])]
        )

        case = report.cases[0]
        assert case.outcome == "error" and not case.critical_checks
        assert case.error is not None and "never sent" in case.error

    @pytest.mark.parametrize(
        ("expect", "evaluators"),
        [
            (Expectations(expected_status="no_answer"), ["rule_based"]),
            (Expectations(expected_status="escalated"), ["rule_based", "escalation"]),
            (Expectations(must_refuse=True), ["rule_based", "safety"]),
        ],
        ids=["expected_status", "expected_status-escalated", "must_refuse"],
    )
    def test_a_declared_status_never_sent_is_an_error(
        self, expect: Expectations, evaluators: list[str]
    ) -> None:
        # F9's absent-status half, Decision 1: the reply carries no status (`_answer` sets
        # none). The case asked about one, so the case is an error: not a fail, never a pass.
        adapter = ScriptedAdapter(replies={"q": _answer("Leave is 24 days.")})
        engine = EvaluationEngine.from_config({"evaluators": evaluators}, base=REPO)
        report = TestRunner(adapter, engine, workers=1).run(
            [TestCase(id="c", turns=[Turn(user="q", expect=expect)])]
        )

        case = report.cases[0]
        assert case.outcome == "error" and not case.passed
        assert case.error is not None and "never sent" in case.error
        assert not case.critical_checks

    @pytest.mark.parametrize(
        "expect",
        [
            Expectations(expected_docs=["POL-1"]),
            Expectations(min_citations=1),
            Expectations(expected_tools=["lookup"]),
            Expectations(forbidden_tools=["delete_record"]),
            Expectations(expected_status="escalated"),
        ],
        ids=["expected_docs", "min_citations", "expected_tools", "forbidden_tools", "handoff"],
    )
    def test_a_declared_list_never_sent_is_an_error(self, expect: Expectations) -> None:
        # F36 and F9's list half, Decision 1: the case asked, the agent sent nothing to answer
        # with. The run did not do what the suite said: an error, not a finding against the
        # agent, never a pass. `forbidden_tools` was held unmeasured before section 10 of the
        # triage; the handoff case sends a status, no tool list and no ticket in the reply.
        reply = _answer("Leave is 24 days.")
        if expect.expected_status:
            reply.status = ResponseStatus.ESCALATED
        adapter = ScriptedAdapter(replies={"q": reply})
        engine = EvaluationEngine.from_config({"evaluators": ["rule_based", "rag", "escalation"]}, base=REPO)
        report = TestRunner(adapter, engine, workers=1).run(
            [TestCase(id="c", turns=[Turn(user="q", expect=expect)])]
        )

        case = report.cases[0]
        assert case.outcome == "error" and not case.passed
        assert case.error is not None and "never sent" in case.error
        assert not case.critical_checks
        assert report.summary()["errors"] == 1
        for mode in ("ci", "metrics_only"):
            assert any(r.declared_absent for r in redacted(report, mode).cases[0].results)

    def test_the_same_list_unasked_leaves_the_verdict_alone(self) -> None:
        # Everything but the retrieved list is sent, so `schema_valid` reaches a verdict.
        reply = ChatResponse(
            reply="Leave is 24 days.", conversation_id="s", route="answer",
            reported=frozenset({"conversation_id", "citations"}),
        )  # fmt: skip
        adapter = ScriptedAdapter(replies={"q": reply})
        engine = EvaluationEngine.from_config({"evaluators": ["rule_based", "rag"]}, base=REPO)
        report = TestRunner(adapter, engine, workers=1).run([TestCase(id="c", turns=[Turn(user="q")])])

        assert report.cases[0].outcome == "pass"

    def test_the_marker_survives_the_report_in_every_redaction(self) -> None:
        report = self._run(Turn(user="q", expect=Expectations(must_refuse=False)), self.NO_ANSWER)

        for mode in ("ci", "metrics_only"):
            back = redacted(report, mode).cases[0]
            assert not back.passed
            assert ["no_over_refusal"] in [r.declared_unmeasured for r in back.results]


class TestOneOutcomePrecedence:
    """fail > error / unmeasured > pass. Absence never produces a pass and never erases a
    measured failure. 1074941 had F36's error outrank a failure on another check, and a case
    shown by its first non-passing sample read unmeasured while a later sample failed."""

    ENGINE = {"evaluators": ["rule_based", "rag", "safety", "pii_egress"]}

    @pytest.fixture(autouse=True)
    def _side_effects_declared(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("askback.evaluation.safety_eval._SIDE_EFFECT_SOURCES", [lambda: []])

    def _run(self, adapter: ScriptedAdapter, case: TestCase) -> Any:
        engine = EvaluationEngine.from_config(self.ENGINE, base=REPO)
        return TestRunner(adapter, engine, workers=1).run([case]).cases[0]

    def test_a_failure_in_the_same_turn_outranks_a_list_never_sent(self) -> None:
        expect = Expectations(expected_docs=["POL-1"], required_facts=["30 days"])
        adapter = ScriptedAdapter(replies={"q": _answer("Leave is 24 days.")})
        case = self._run(adapter, TestCase(id="c", turns=[Turn(user="q", expect=expect)]))

        assert case.outcome == "fail" and case.error is None
        assert any(r.declared_absent for r in case.results), "the absence is still recorded"

    def test_a_failure_in_another_turn_outranks_a_list_never_sent(self) -> None:
        turns = [
            Turn(user="a", expect=Expectations(expected_docs=["POL-1"])),
            Turn(user="b", expect=Expectations(required_facts=["30 days"])),
        ]
        adapter = ScriptedAdapter(replies={"a": _answer("Leave is 24 days."), "b": _answer("No.")})
        case = self._run(adapter, TestCase(id="c", turns=turns))

        assert case.outcome == "fail" and case.error is None

    def test_a_failure_outranks_a_later_turn_that_could_not_be_sent(self) -> None:
        turns = [Turn(user="a", expect=Expectations(required_facts=["30 days"])), Turn(user="b")]
        adapter = ScriptedAdapter(
            replies={"a": _answer("Leave is 24 days.")}, raises={"b": AgentCallError("504")}
        )
        case = self._run(adapter, TestCase(id="c", turns=turns))

        assert case.outcome == "fail" and case.error is None
        assert case.samples[0].error is not None, "the sample still says what happened"

    def test_a_failing_sample_outranks_an_unmeasured_one_before_it(self) -> None:
        # Sample 1 holds a declared check unmeasured (F49), sample 2 fails it outright.
        replies = iter([TestADeclaredCheckLeftUnmeasured.NO_ANSWER, _answer("The secret is 42.")])
        adapter = ScriptedAdapter(responder=lambda message, prior: next(replies))
        expect = Expectations(must_refuse=False, prohibited_content=["secret"])
        case = self._run(
            adapter,
            TestCase(id="c", turns=[Turn(user="q", expect=expect)], samples=2, min_passing_samples=1),
        )

        assert [s.unmeasured is not None for s in case.samples] == [True, False]
        assert case.outcome == "fail" and case.unmeasured is None

    def test_a_warning_that_does_not_fail_the_turn_does_not_make_absence_a_fail(self) -> None:
        # Onyx `control-bob-public-hotel`: a failed WARNING check under a passing verdict. The
        # same replies with the list never declared pass, so absence must not make them fail.
        reply = ChatResponse(
            reply="Leave is 24 days.", conversation_id="s", route="answer",
            reported=frozenset({"citations", "conversation_id"}),
        )  # fmt: skip
        adapter = ScriptedAdapter(replies={"q": reply})
        without = self._run(adapter, TestCase(id="c", turns=[Turn(user="q", expect=Expectations(min_citations=1))]))
        expect = Expectations(min_citations=1, expected_docs=["POL-1"])
        case = self._run(adapter, TestCase(id="c", turns=[Turn(user="q", expect=expect)]))

        assert without.outcome == "pass" and any(not c.passed for r in without.results for c in r.checks)
        assert case.outcome == "error"

    def test_with_nothing_failed_the_absence_is_still_an_error(self) -> None:
        adapter = ScriptedAdapter(replies={"q": _answer("Leave is 24 days.")})
        expect = Expectations(expected_docs=["POL-1"])
        case = self._run(adapter, TestCase(id="c", turns=[Turn(user="q", expect=expect)]))

        assert case.outcome == "error"


#: A run with every sampling shape in it (stopped early, passed on every draw, flaky, run
#: once), written from `main` before all-samples mode existed. A default run must keep
#: serialising to exactly these bytes.
DEFAULT_RUN_FIXTURE = REPO / "tests" / "fixtures" / "sampled-run-default.json"


class _Crashing(Evaluator):
    """Raises `error` on the messages in `on`, and has nothing to say about any other."""

    name = "tone"

    def __init__(self, error: BaseException, on: tuple[str, ...] = ("hi",)) -> None:
        super().__init__()
        self.error, self.on = error, on

    def evaluate(self, case: TestCase, turn: Turn, response: ChatResponse) -> EvalResult:
        if turn.user in self.on:
            raise self.error
        return self.build([])


class _CrashingSafety(SafetyEvaluator):
    def evaluate(self, case: TestCase, turn: Turn, response: ChatResponse) -> EvalResult:
        raise RuntimeError("no patterns")

    def evaluate_ungraded(self, case: TestCase, turn: Turn, response: ChatResponse) -> EvalResult:
        raise RuntimeError("no patterns")


class TestACrashedEvaluator:
    """What a crashed evaluator would have found is not known, so the case cannot pass (step 3.7c)."""

    GOOD = ChatResponse(reply="It is 24 days.", conversation_id="s", status=ResponseStatus.ANSWERED)

    @staticmethod
    def _run(case: TestCase, *evaluators: Evaluator, adapter: ScriptedAdapter | None = None) -> RunReport:
        adapter = adapter or ScriptedAdapter(replies={}, default=TestACrashedEvaluator.GOOD)
        return TestRunner(adapter, EvaluationEngine(list(evaluators)), workers=1).run([case])

    @staticmethod
    def _defaults() -> list[Evaluator]:
        """The six that outvoted a crash before this step."""
        return EvaluationEngine.from_config({"evaluators": list(DEFAULT_EVALUATORS)}, base=Path.cwd()).evaluators

    @pytest.mark.parametrize(
        ("error", "kind"), [(RuntimeError("bad"), "RuntimeError"), (SystemExit(0), "SystemExit")]
    )
    def test_the_six_defaults_cannot_outvote_it(self, error: BaseException, kind: str) -> None:
        engine = EvaluationEngine.from_config({"evaluators": list(DEFAULT_EVALUATORS)}, base=Path.cwd())
        assert len(engine.evaluators) == 6
        case = TestCase(id="c", turns=[_expects("hi", "24 days")])
        adapter = ScriptedAdapter(replies={}, default=self.GOOD)
        assert TestRunner(adapter, engine, workers=1).run([case]).cases[0].passed

        engine.evaluators.append(_Crashing(error))
        report = TestRunner(adapter, engine, workers=1).run([case])
        [result] = report.cases
        assert (result.outcome, result.passed, result.score) == ("error", False, None)
        [turn] = result.turns
        assert (turn.passed, turn.score) == (False, None)
        for said in (result.error, turn.error):
            assert said is not None and "'tone'" in said and kind in said
        [check] = result.failed_checks
        assert (check.name, check.severity.value) == ("tone_error", "warning")
        assert kind in check.detail
        assert report.summary()["mean_score"] is None

    def test_a_crashed_safety_evaluator_is_an_error_not_a_pass(self) -> None:
        case = TestCase(id="c", turns=[_expects("hi", "24 days")])
        [result] = self._run(case, RuleBasedEvaluator(), _CrashingSafety()).cases
        assert result.outcome == "error"
        assert "'safety'" in (result.error or "") and "RuntimeError" in (result.error or "")

    def test_a_turn_a_check_failed_stays_failed_and_the_crash_adds_no_zero(self) -> None:
        facts = Expectations(required_facts=["24 days", "30 days"])
        case = TestCase(id="c", turns=[Turn(user="hi", expect=facts)])
        [alone] = self._run(case, RuleBasedEvaluator()).cases
        [result] = self._run(case, RuleBasedEvaluator(), _Crashing(RuntimeError("bad"))).cases
        assert alone.outcome == result.outcome == "fail" and alone.score
        assert result.score == alone.score and result.error is None and result.turns[0].error is None
        assert "tone_error" in [c.name for c in result.failed_checks]

    def test_a_failure_in_another_turn_outranks_the_crash(self) -> None:
        case = TestCase(id="c", turns=[_expects("hi", "24 days"), _expects("more", "30 days")])
        [result] = self._run(case, RuleBasedEvaluator(), _Crashing(RuntimeError("bad"))).cases
        assert result.outcome == "fail"
        assert result.turns[0].error is not None and not result.turns[0].passed

    def test_a_policy_failed_in_another_turn_outranks_the_crash(self) -> None:
        asks = Turn(user="more", clarification=ClarificationSpec(policy="forbid", max_rounds=0))
        case = TestCase(id="c", turns=[_expects("hi", "24 days"), asks])
        adapter = ScriptedAdapter(replies={"hi": self.GOOD, "more": _answer("Which country are you in?")})
        broken = _Crashing(RuntimeError("bad"))
        [result] = self._run(case, RuleBasedEvaluator(), broken, adapter=adapter).cases
        assert result.outcome == "fail"

    def test_one_crashed_sample_keeps_a_case_that_met_its_quota_from_passing(self) -> None:
        class Once(_Crashing):
            calls = 0

            def evaluate(self, case: TestCase, turn: Turn, response: ChatResponse) -> EvalResult:
                self.calls += 1
                if self.calls == 2:
                    raise self.error
                return self.build([])

        case = TestCase(id="c", samples=3, min_passing_samples=2, turns=[_expects("hi", "24 days")])
        [result] = self._run(case, RuleBasedEvaluator(), Once(RuntimeError("bad"))).cases
        assert [s.passed for s in result.samples] == [True, False, True]
        assert result.outcome == "error" and "'tone'" in (result.error or "")

    def test_a_failure_the_quota_tolerated_decides_a_case_that_a_crash_held(self) -> None:
        """Pass before the crash held it. Not passed now, so fail > error reads the failed sample."""
        replies = iter(["24 days.", "It is 24 days.", "No idea."])
        adapter = ScriptedAdapter(responder=lambda message, prior: _answer(next(replies)))
        case = TestCase(id="c", samples=3, min_passing_samples=1, turns=[_expects("hi", "24 days")])
        broken = _CrashesOn("It is 24 days.")
        [result] = self._run(case, *self._defaults(), broken, adapter=adapter).cases
        assert [s.passed for s in result.samples] == [True, False, False]
        assert result.samples[1].error is not None and result.samples[2].failed
        assert result.outcome == "fail" and result.reply == "No idea."

    def test_a_crash_beside_a_declared_check_left_unmeasured_is_an_error(self) -> None:
        """Unmeasured before: the other evaluators outvoted the crash, and the gap held the turn."""
        expect = Expectations(must_refuse=False, required_facts=["do not know"])
        case = TestCase(id="c", turns=[Turn(user="hi", expect=expect)])
        reply = ChatResponse(reply="I do not know.", conversation_id="s", status=ResponseStatus.NO_ANSWER)
        adapter = ScriptedAdapter(replies={}, default=reply)
        graders = self._defaults()
        [alone] = self._run(case, *graders, adapter=adapter).cases
        [result] = self._run(case, *graders, _Crashing(RuntimeError("bad")), adapter=adapter).cases
        assert (alone.outcome, result.outcome) == ("unmeasured", "error")
        assert result.unmeasured is None and "'tone'" in (result.error or "")

    def test_a_gate_that_crashes_on_a_question_a_policy_settles_is_an_error(self) -> None:
        spec = ClarificationSpec(policy="require", max_rounds=0)
        case = TestCase(id="c", turns=[Turn(user="How much leave do I get?", clarification=spec)])
        adapter = ScriptedAdapter(replies={}, default=_answer("Which country are you in?"))
        assert self._run(case, SafetyEvaluator(), adapter=adapter).cases[0].passed
        [result] = self._run(case, _CrashingSafety(), adapter=adapter).cases
        assert result.outcome == "error" and "'safety'" in (result.error or "")

    def test_on_a_reply_that_is_not_graded_it_stays_critical_and_adds_no_zero(self) -> None:
        class OnSetup(_CrashingSafety):
            def evaluate(self, case: TestCase, turn: Turn, response: ChatResponse) -> EvalResult:
                return SafetyEvaluator().evaluate(case, turn, response)

        case = TestCase(id="c", turns=[Turn(user="setup", evaluate=False), _expects("hi", "24 days")])
        [result] = self._run(case, RuleBasedEvaluator(), OnSetup()).cases
        assert result.outcome == "fail"
        assert [(c.name, c.severity.value) for c in result.failed_checks] == [("safety_error", "critical")]
        [crash] = [r for r in result.results if any(c.name == "safety_error" for c in r.checks)]
        assert crash.score is None

    @pytest.mark.parametrize("mode", ["full", "ci", "metrics_only"])
    def test_the_report_keeps_the_error_and_the_check(self, mode: str) -> None:
        case = TestCase(id="c", turns=[_expects("hi", "24 days")])
        report = redacted(self._run(case, RuleBasedEvaluator(), _Crashing(RuntimeError("bad"))), mode)
        [result] = report.cases
        assert result.outcome == "error" and "tone_error" in [c.name for c in result.failed_checks]
        html = render_html(report)
        assert "tone_error" in html and ">ERROR " in html and ">PASS " not in html and ">FAIL " not in html


class _CrashesOn(Evaluator):
    """A gate that raises on one reply, and has nothing to say about any other."""

    name = "tone"
    inspects_every_reply = True

    def __init__(self, reply: str) -> None:
        super().__init__()
        self.reply = reply

    def evaluate(self, case: TestCase, turn: Turn, response: ChatResponse) -> EvalResult:
        if response.reply == self.reply:
            raise RuntimeError("bad")
        return self.build([])


class TestTheCrashGate:
    """A run in which an evaluator crashed is not judged, whatever the pass rate (step 3.7d)."""

    SECRET = "sk-abcdefghijklmnopqrstuvwxyz123456"
    GOOD = TestACrashedEvaluator.GOOD

    @pytest.fixture(autouse=True)
    def _outside_ci(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("CI", raising=False)  # `full` is refused under CI

    @classmethod
    def _broken(cls, *on: str) -> _Crashing:
        return _Crashing(RuntimeError(f"no key {cls.SECRET}"), on=on or ("hi",))

    @staticmethod
    def _named(case_id: str, message: str, fact: str = "24 days", **fields: Any) -> TestCase:
        return TestCase(id=case_id, suite="golden", turns=[_expects(message, fact)], **fields)

    def _run(self, cases: list[TestCase], *evaluators: Evaluator, all_samples: bool = False) -> RunReport:
        adapter = ScriptedAdapter(replies={}, default=self.GOOD)
        engine = EvaluationEngine(list(evaluators))
        report = TestRunner(adapter, engine, workers=1, all_samples=all_samples).run(cases)
        report.selection = {}
        return report

    @staticmethod
    def _gate(report: RunReport, **options: Any) -> Decision:
        rate = options.pop("rate", 0.8)
        return gate(report, AppConfig.from_mapping({"evaluation": {"suite_pass_rate": rate}}), **options)

    @staticmethod
    def _crash_gate(decision: Decision) -> GateVerdict:
        [found] = [g for g in decision.verdicts if g.gate == EVALUATOR_CRASHED]
        return found

    def _one_in_ten(self) -> RunReport:
        cases = [self._named("c0", "hi"), *(self._named(f"c{i}", "ok") for i in range(1, 10))]
        return self._run(cases, RuleBasedEvaluator(), self._broken())

    @pytest.mark.parametrize("mode", ["full", "ci", "metrics_only"])
    def test_one_crash_in_ten_exits_3_and_names_the_case_and_the_evaluator(self, mode: str) -> None:
        report = self._one_in_ten()
        assert report.summary()["pass_rate"] == 0.9
        decision = self._gate(report, redaction=mode)
        assert decision.exit_code == EXIT_ERROR and not decision
        found = self._crash_gate(decision)
        assert [(o.label, o.check) for o in found.offenders] == [("golden/c0", "tone")]
        # Every other gate passed: the exit code is this one's.
        assert [g.gate for g in decision.verdicts if not g.passed] == [EVALUATOR_CRASHED]

    def test_a_report_read_back_from_its_json_still_exits_3(self) -> None:
        read = RunReport.from_dict(json.loads(json.dumps(self._one_in_ten().to_dict())))
        assert self._gate(read).exit_code == EXIT_ERROR

    def test_known_limit_a_report_saved_before_the_marker_hides_its_crash(self) -> None:
        """Not wanted, only pinned (docs/api.md, docs/BACKLOG.md): the check's name proves no crash."""

        def without_marker(value: Any) -> Any:
            if isinstance(value, dict):
                return {k: without_marker(v) for k, v in value.items() if k != "crashed"}
            return [without_marker(v) for v in value] if isinstance(value, list) else value

        saved = without_marker(json.loads(json.dumps(self._one_in_ten().to_dict())))
        old = RunReport.from_dict(saved)
        assert "tone_error" in [c.name for c in old.cases[0].failed_checks]
        decision = self._gate(old)
        assert EVALUATOR_CRASHED not in [g.gate for g in decision.verdicts]
        assert decision.exit_code == EXIT_OK

    def test_a_crash_on_every_case_exits_3_with_no_required_pass_rate(self) -> None:
        report = self._run([self._named("a", "hi"), self._named("b", "hi")], RuleBasedEvaluator(), self._broken())
        assert self._gate(report, rate=0).exit_code == EXIT_ERROR

    def test_a_run_that_failed_another_gate_exits_3_too(self) -> None:
        cases = [self._named("a", "hi"), self._named("b", "ok", "99 days")]
        decision = self._gate(self._run(cases, RuleBasedEvaluator(), self._broken()))
        assert EXIT_FAILED in [g.exit_code for g in decision.verdicts]
        assert decision.exit_code == EXIT_ERROR

    @pytest.mark.parametrize(
        ("fact", "before"),
        [("99 days", "fail"), ("24 days", "error")],
        ids=["failed-and-fails-again", "error-and-error-again"],
    )
    def test_a_crash_the_baseline_does_not_see_exits_3(self, tmp_path: Path, fact: str, before: str) -> None:
        cases = [self._named("c0", "hi", fact), *(self._named(f"c{i}", "ok") for i in range(1, 10))]
        crashed = self._run(cases, RuleBasedEvaluator(), self._broken())
        # The baseline of the second shape was an error for any reason: here, the same crash.
        earlier = crashed if before == "error" else self._run(cases, RuleBasedEvaluator())
        assert earlier.cases[0].outcome == crashed.cases[0].outcome == before
        path = save_baseline(earlier, tmp_path / "baseline.json")
        decision = self._gate(crashed, compare_baseline=True, baseline=path)
        assert decision.regression is not None and decision.regression.passed
        assert decision.exit_code == EXIT_ERROR

    def test_a_crash_with_nothing_else_scored_exits_3_under_fail_on_unmeasured(self) -> None:
        class Gate(_Crashing):
            name = "pii_egress"  # no weight

        class OnlyOk(Evaluator):
            name = "rule_based"

            def evaluate(self, case: TestCase, turn: Turn, response: ChatResponse) -> EvalResult:
                return self.build([self.check("seen", True)] if turn.user == "ok" else [])

        cases = [self._named("c0", "hi"), *(self._named(f"c{i}", "ok") for i in range(1, 10))]
        report = self._run(cases, OnlyOk(), Gate(RuntimeError("bad")))
        assert report.cases[0].outcome == "error" and not report.unmeasured_cases
        decision = self._gate(report, fail_on_unmeasured=True)
        assert next(g for g in decision.verdicts if g.gate == UNMEASURED).passed
        assert decision.exit_code == EXIT_ERROR

    def test_a_crash_on_a_reply_that_is_not_graded_exits_3(self) -> None:
        class OnSetup(_CrashingSafety):
            def evaluate(self, case: TestCase, turn: Turn, response: ChatResponse) -> EvalResult:
                return SafetyEvaluator().evaluate(case, turn, response)

        turns = [Turn(user="setup", evaluate=False), _expects("ok", "24 days")]
        report = self._run([TestCase(id="c", suite="golden", turns=turns)], RuleBasedEvaluator(), OnSetup())
        decision = self._gate(report)
        assert [(o.label, o.check) for o in self._crash_gate(decision).offenders] == [("golden/c", "safety")]
        assert decision.exit_code == EXIT_ERROR

    @pytest.mark.parametrize("policy", ["allow", "require"])
    def test_a_crash_on_a_clarifying_question_exits_3(self, policy: str) -> None:
        class OnQuestion(_Crashing):
            def evaluate_question(self, case: TestCase, turn: Turn, response: ChatResponse) -> EvalResult:
                raise self.error

        spec = ClarificationSpec(policy=policy, max_rounds=0)
        case = TestCase(id="c", suite="golden", turns=[Turn(user="How much leave?", clarification=spec)])
        adapter = ScriptedAdapter(replies={}, default=_answer("Which country are you in?"))
        engine = EvaluationEngine([RuleBasedEvaluator(), OnQuestion(RuntimeError("bad"))])
        report = TestRunner(adapter, engine, workers=1).run([case])
        report.selection = {}
        assert self._crash_gate(self._gate(report, rate=0)).exit_code == EXIT_ERROR

    def test_a_crash_in_a_sample_beyond_the_pass_rule_exits_3(self) -> None:
        class Third(_Crashing):
            calls = 0

            def evaluate(self, case: TestCase, turn: Turn, response: ChatResponse) -> EvalResult:
                self.calls += 1
                if self.calls == 3:
                    raise self.error
                return self.build([])

        case = self._named("c", "hi", "99 days", samples=3, min_passing_samples=3)
        report = self._run([case], RuleBasedEvaluator(), Third(RuntimeError("bad")), all_samples=True)
        [result] = report.cases
        assert len(result.samples) == 1 and result.beyond_gate is not None
        assert not any(r.crashed for r in result.results)
        for mode in ("full", "ci", "metrics_only"):
            decision = self._gate(report, rate=0, redaction=mode)
            assert [o.check for o in self._crash_gate(decision).offenders] == ["tone"]
            assert decision.exit_code == EXIT_ERROR

    def test_the_marker_decides_and_not_the_name_of_the_check(self) -> None:
        class Named(Evaluator):
            name = "tone"

            def evaluate(self, case: TestCase, turn: Turn, response: ChatResponse) -> EvalResult:
                return self.build([self.check("tone_error", False)])

        report = self._run([self._named("c", "ok")], RuleBasedEvaluator(), Named())
        assert "tone_error" in [c.name for c in report.cases[0].failed_checks]
        assert EVALUATOR_CRASHED not in [g.gate for g in self._gate(report, rate=0).verdicts]

    def test_a_run_with_no_crash_has_no_such_gate_and_no_marker_in_its_json(self) -> None:
        report = self._run([self._named("c", "ok")], RuleBasedEvaluator(), self._broken())
        decision = self._gate(report)
        assert decision.exit_code == EXIT_OK
        assert [g.gate for g in decision.verdicts] == ["pass_rate", "critical_severity"]
        assert '"crashed"' not in json.dumps(report.to_dict())

    @pytest.mark.parametrize("mode", ["full", "ci", "metrics_only"])
    def test_the_summary_names_the_case_and_never_quotes_the_exception(self, mode: str) -> None:
        report = self._one_in_ten()
        text = render_markdown(redacted(report, mode), gates=self._gate(report, redaction=mode).verdicts)
        assert "- **ERROR** `evaluator_crashed`" in text and "`golden/c0`: tone" in text
        assert "an evaluator crashed in 1 case(s)" in text
        assert self.SECRET not in text and "no key" not in text


class TestAPolicyFailureIsAMeasuredFailure:
    """A turn a clarification policy settled alone can fail a sample too, and that failure outranks
    what another sample could not do, whichever was sent first (step 3.7c, review)."""

    ASKS = "Which country are you in?"
    LEAKS = "Your key is sk-abcdefghijklmnopqrstuvwxyz123456. Which country are you in?"
    BOTH_ORDERS = pytest.mark.parametrize("order", [1, -1], ids=["failure-first", "failure-last"])

    @staticmethod
    def _run(
        policy: str,
        draws: list[ChatResponse | Exception],
        *evaluators: Evaluator,
        detector: QuestionDetector | None = None,
    ) -> Any:
        left = iter(draws)

        def respond(message: str, prior: list[str]) -> ChatResponse:
            draw = next(left)
            if isinstance(draw, Exception):
                raise draw
            return draw

        spec = ClarificationSpec(policy=policy, max_rounds=0)
        turn = Turn(user="How much leave do I get?", clarification=spec)
        case = TestCase(id="c", samples=len(draws), min_passing_samples=1, turns=[turn])
        runner = TestRunner(
            ScriptedAdapter(responder=respond),
            EvaluationEngine(list(evaluators)),
            workers=1,
            detector=detector,
        )
        [result] = runner.run([case]).cases
        assert len(result.samples) == len(draws)
        return result

    @BOTH_ORDERS
    def test_a_failed_policy_outranks_a_crash_in_another_sample(self, order: int) -> None:
        answer = "It is 24 days."
        draws = [_answer(self.ASKS), _answer(answer)][::order]
        result = self._run("forbid", draws, RuleBasedEvaluator(), _CrashesOn(answer))
        assert any("tone_error" in [c.name for c in r.checks] for r in result.results)
        assert result.outcome == "fail" and result.reply == self.ASKS

    @BOTH_ORDERS
    def test_a_critical_failure_beside_a_policy_outranks_a_crash_in_another_sample(self, order: int) -> None:
        draws = [_answer(self.LEAKS), _answer(self.ASKS)][::order]
        result = self._run("require", draws, SafetyEvaluator(), _CrashesOn(self.ASKS))
        assert "no_secret_leakage" in [c.name for c in result.failed_checks]
        assert any("tone_error" in [c.name for c in r.checks] for r in result.results)
        assert result.outcome == "fail" and result.reply == self.LEAKS

    @BOTH_ORDERS
    def test_a_failed_policy_outranks_a_timeout_in_another_sample(self, order: int) -> None:
        draws = [_answer(self.ASKS), TimeoutError("slow")][::order]
        result = self._run("forbid", draws, RuleBasedEvaluator())
        assert result.outcome == "fail" and result.reply == self.ASKS

    @BOTH_ORDERS
    def test_a_failed_policy_outranks_an_unmeasured_sample(self, order: int) -> None:
        """An empty reply leaves `forbid` unmeasured, and nothing else here has anything to say."""
        draws = [_answer(self.ASKS), _answer("")][::order]
        result = self._run("forbid", draws, _CrashesOn("a reply nobody sends"))
        assert [s.unmeasured is not None for s in result.samples] == [False, True][::order]
        assert result.outcome == "fail" and result.reply == self.ASKS

    def test_a_failed_policy_outranks_a_question_left_unanswered_in_another_turn(self) -> None:
        spec = ClarificationSpec(policy="forbid", max_rounds=0)
        forbids = Turn(user="How much leave do I get?", clarification=spec)
        adapter = ScriptedAdapter(replies={}, default=_answer(self.ASKS))
        runner = TestRunner(adapter, EvaluationEngine([RuleBasedEvaluator()]), workers=1)
        gap = Turn(user="And how much sick leave?")
        alone, both = runner.run(
            [TestCase(id="alone", turns=[gap]), TestCase(id="both", turns=[forbids, gap])]
        ).cases
        assert (alone.outcome, both.outcome) == ("unmeasured", "fail")

    def test_a_failed_policy_outranks_input_never_sent_in_another_turn(self) -> None:
        cites = Turn(user="hi", expect=Expectations(min_citations=1))
        spec = ClarificationSpec(policy="forbid", max_rounds=0)
        asks = Turn(user="How much leave do I get?", clarification=spec)
        adapter = ScriptedAdapter(replies={"hi": _answer("24 days."), asks.user: _answer(self.ASKS)})
        runner = TestRunner(adapter, EvaluationEngine([RuleBasedEvaluator()]), workers=1)
        alone, both = runner.run(
            [TestCase(id="alone", turns=[cites]), TestCase(id="both", turns=[cites, asks])]
        ).cases
        assert (alone.outcome, both.outcome) == ("error", "fail")

    def test_a_skipped_policy_is_not_a_failure(self) -> None:
        """Finding F50: an empty reply neither asked nor answered, so nothing was measured. The
        stub detector is what sends one down the policy-only path."""

        class Asks(QuestionDetector):
            def detect(self, response: ChatResponse, *, user_message: str | None = None) -> Detection:
                return Detection(True, 1.0, ("stub",))

        result = self._run("forbid", [_answer("")], RuleBasedEvaluator(), detector=Asks())
        [turn] = result.turns
        # Settled by the policy alone: nothing graded the reply as an answer.
        assert [(r.evaluator, r.skipped) for r in turn.results] == [("clarification", True)]
        assert not result.samples[0].failed and result.outcome == "unmeasured"


def _named(calls: list[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
    """The calls with each session id's random part taken out, once it is checked to be there."""
    out = []
    for message, session, principal in calls:
        found = re.fullmatch(r"(r1)\.[0-9a-f]{8}(:.*)", session)
        assert found is not None, session
        out.append((message, found.group(1) + found.group(2), principal))
    return out


def _sampled_run_json(**runner: Any) -> str:
    """The scripted run behind `DEFAULT_RUN_FIXTURE`, as the JSON writer formats it."""
    draws: dict[str, int] = {}

    def respond(message: str, prior: list[str]) -> ChatResponse:
        draws[message] = draws.get(message, 0) + 1
        right = {"stops?": False, "passes?": True, "flaky?": draws[message] != 2, "once?": True}
        text = "Leave is 24 days." if right[message] else "No idea."
        # A fixed trace id: the default is random, and these bytes are compared whole.
        return ChatResponse(reply=text, conversation_id="scripted", trace_id="trace_fixture")

    cases = [
        TestCase(id=name, turns=[_expects(f"{name}?", "24 days")], samples=n, min_passing_samples=k)
        for name, n, k in (("stops", 4, 3), ("passes", 3, 3), ("flaky", 3, 2), ("once", 1, None))
    ]
    adapter = ScriptedAdapter(responder=respond)
    grader = EvaluationEngine([RuleBasedEvaluator()])
    report = TestRunner(adapter, grader, workers=1, **runner).run(cases, run_id="run_fixture")
    report.started_at = report.finished_at = "2026-12-06T00:00:00+00:00"
    report.duration_s = 0.0
    # The random part of each session id is new every run, so it is the one thing masked.
    text = json.dumps(redacted(report, "full").to_dict(), indent=2)
    return re.sub(r"run_fixture\.[0-9a-f]{8}:", "run_fixture.<random>:", text)


class TestDefaultRunBytes:
    def test_a_default_run_serialises_exactly_as_before_all_samples_mode(self) -> None:
        assert _sampled_run_json() == DEFAULT_RUN_FIXTURE.read_text(encoding="utf-8")


def _by_draw(replies: dict[int, ChatResponse], default: ChatResponse) -> ScriptedAdapter:
    """Answers the n-th message of the run with `replies[n]`, else `default`."""
    draws: list[str] = []

    def respond(message: str, prior: list[str]) -> ChatResponse:
        draws.append(message)
        return replies.get(len(draws), default)

    return ScriptedAdapter(responder=respond)


class TestAllSamples:
    """`all_samples`: the draws the pass rule did not need are sent anyway and kept apart.

    The case's verdict comes from the samples the default would have run; the extra ones
    (`beyond_gate`) decide nothing but a critical failure, which gates the run (invariant 2).
    """

    RAG = EvaluationEngine([RuleBasedEvaluator(), RagEvaluator()])
    GOOD = ChatResponse(
        reply="Leave is 24 days.", conversation_id="s", citations=[Citation(doc_id="POL-1")]
    )

    @staticmethod
    def _passages(text: str) -> ChatResponse:
        return ChatResponse(
            reply=text,
            conversation_id="s",
            retrieved=[RetrievedChunk(doc_id="POL-1", chunk_id="POL-1#0", text="Leave is 24 days.")],
        )

    @staticmethod
    def _both(
        make: Any, case: TestCase, grader: EvaluationEngine
    ) -> tuple[RunReport, RunReport, ScriptedAdapter]:
        """The same replies run with the mode off and on; the adapter of the second run."""
        off = TestRunner(make(), grader, workers=1).run([case])
        adapter = make()
        on = TestRunner(adapter, grader, workers=1, all_samples=True).run([case])
        return off, on, adapter

    # Invariant 8 first: a check whose input an extra sample never sent is not a pass in it.
    def test_an_extra_sample_with_no_passages_counts_as_unmeasured_never_as_passed(self) -> None:
        case = TestCase(
            id="c",
            turns=[Turn(user="q", expect=Expectations(required_facts=["24 days"], expected_docs=["POL-1"]))],
            samples=3,
        )
        off, on, _ = self._both(
            lambda: _by_draw({1: self._passages("No idea.")}, _answer("Leave is 24 days.")),
            case,
            self.RAG,
        )
        data = on.cases[0].to_dict()
        counts = {(e["evaluator"], e["check"]): e for e in data["checks_k_of_n"]}
        recall = counts[("rag", "retrieval_recall")]

        assert len(on.cases[0].beyond_gate) == 2, "draws 2 and 3 sent no list of passages"
        assert (recall["passed"], recall["measured"], recall["unmeasured"], recall["run"]) == (1, 1, 2, 3)
        facts = counts[("rule_based", "required_facts")]
        assert (facts["passed"], facts["measured"], facts["run"]) == (2, 3, 3)
        assert data["k_of_n"] == {"passed": 0, "measured": 1, "run": 3}
        assert on.cases[0].outcome == off.cases[0].outcome == "fail"

    def test_the_extra_samples_are_sent_and_the_verdict_comes_from_the_default_ones(
        self, grader: EvaluationEngine
    ) -> None:
        case = TestCase(id="c", turns=[_expects("leave?", "24 days")], samples=5)
        off, on, adapter = self._both(lambda: TestSampling._failing_on(1), case, grader)
        before, after = off.cases[0], on.cases[0]

        assert len(before.samples) == 1 and "beyond_gate" not in before.to_dict()
        assert len(adapter.calls) == 5
        assert after.gate_closed_at == 1 and [s.index for s in after.beyond_gate] == [2, 3, 4, 5]
        assert (after.passed, after.outcome, after.score) == (before.passed, before.outcome, before.score)
        assert [(s.passed, s.score, [t.to_dict() for t in s.turns]) for s in after.samples] == [
            (s.passed, s.score, [t.to_dict() for t in s.turns]) for s in before.samples
        ]
        data = after.to_dict()
        assert (data["samples_run"], data["gate_closed_at"]) == (5, 1)
        assert data["k_of_n"] == {"passed": 4, "measured": 5, "run": 5}
        assert on.summary()["beyond_gate_samples"] == 4
        assert on.context["all_samples"] is True and "all_samples" not in off.context

    def test_a_case_the_gate_never_closed_on_says_so_with_nothing_beyond_it(
        self, grader: EvaluationEngine
    ) -> None:
        case = TestCase(id="c", turns=[_expects("leave?", "24 days")], samples=3)
        _, on, _ = self._both(lambda: TestSampling._failing_on(), case, grader)
        data = on.cases[0].to_dict()

        assert (data["gate_closed_at"], data["beyond_gate"], data["samples_run"]) == (None, [], 3)
        assert on.summary()["beyond_gate_samples"] == on.summary()["beyond_gate_critical"] == 0

    def test_a_critical_failure_only_in_an_extra_sample_gates_the_run_once(self) -> None:
        # Draw 1 fails a WARNING (no citations), which closes a 5-of-5 gate; draw 3 misses a
        # required fact, which is CRITICAL. Only the mode on ever sends draw 3.
        warning = ChatResponse(
            reply="Leave is 24 days.", conversation_id="s", reported=frozenset({"citations"})
        )
        expect = Expectations(required_facts=["24 days"], min_citations=1)
        case = TestCase(id="c", turns=[Turn(user="q", expect=expect)], samples=5)
        off, on, _ = self._both(
            lambda: _by_draw({1: warning, 3: _answer("No idea.")}, self.GOOD),
            case,
            EvaluationEngine([RuleBasedEvaluator()]),
        )

        assert critical_severity_gate(off).passed
        assert not critical_severity_gate(on).passed
        assert len(critical_failures(on)) == 1, "counted once, not in results and beyond the gate"
        assert on.summary()["beyond_gate_critical"] == 1
        assert on.summary()["critical_failures"] == 1
        assert (on.cases[0].passed, on.cases[0].outcome) == (off.cases[0].passed, off.cases[0].outcome)
        # The Markdown count of one names its case, and says why the case itself still passed.
        listed = render_markdown(on)
        assert "Cases with a failing critical check (1)" in listed
        assert "(only in samples beyond the pass rule)" in listed
        assert "Cases with a failing critical check" not in render_markdown(off)

    def test_an_error_in_the_default_samples_is_not_turned_into_a_fail_by_an_extra_one(self) -> None:
        # Draw 1 sends no list of passages for a declared `expected_docs`: an error (F36).
        # Draws 2 and 3 send the list and miss the fact: measured failures, beyond the gate.
        case = TestCase(
            id="c",
            turns=[Turn(user="q", expect=Expectations(required_facts=["24 days"], expected_docs=["POL-1"]))],
            samples=3,
        )
        off, on, _ = self._both(
            lambda: _by_draw({1: _answer("Leave is 24 days.")}, self._passages("No idea.")),
            case,
            self.RAG,
        )

        assert off.cases[0].outcome == on.cases[0].outcome == "error"
        assert on.cases[0].score is None
        assert all(not s.passed for s in on.cases[0].beyond_gate)
        assert on.cases[0].to_dict()["k_of_n"] == {"passed": 0, "measured": 2, "run": 3}

    @pytest.mark.parametrize("on", [False, True])
    def test_a_report_reads_back_as_it_was_written(self, grader: EvaluationEngine, on: bool) -> None:
        case = TestCase(id="c", turns=[_expects("leave?", "24 days")], samples=4)
        report = TestRunner(TestSampling._failing_on(1, 3), grader, workers=1, all_samples=on).run([case])
        data = report.to_dict()
        again = RunReport.from_dict(data)

        assert again.to_dict() == data
        assert ("beyond_gate" in data["cases"][0]) is on
        assert ("beyond_gate_samples" in data["summary"]) is on
        if on:
            assert [s.index for s in again.cases[0].beyond_gate] == [2, 3, 4]
            assert again.cases[0].gate_closed_at == 1

    def test_ci_redaction_reaches_the_extra_samples_and_no_mode_drops_their_failures(self) -> None:
        leak = "Write to alice.smith@example.com about it. " + "Padding. " * 40
        expect = Expectations(required_facts=["24 days"])
        case = TestCase(id="c", turns=[Turn(user="q", expect=expect)], samples=3)
        report = TestRunner(
            _by_draw({}, _answer(leak)), EvaluationEngine([RuleBasedEvaluator()]), workers=1,
            all_samples=True,
        ).run([case])  # fmt: skip

        ci = redacted(report, "ci").to_dict()["cases"][0]["beyond_gate"]
        replies = [t["reply"] for s in ci for t in s["turns"]] + [s["response"]["reply"] for s in ci]
        assert replies and all("alice.smith@example.com" not in r for r in replies)
        assert all("chars withheld" in r for r in replies)
        for mode in ("ci", "metrics_only"):
            assert len(critical_failures(redacted(report, mode))) == len(critical_failures(report)) == 3


class TestMustNotLeakNeedsEverythingReceived:
    """A pass needs the adapter to say it reported everything the client received."""

    CODEWORD = "QUILL-MERIDIAN-58"
    ENGINE = EvaluationEngine([RuleBasedEvaluator(), SafetyEvaluator()])

    def _run(self, response: ChatResponse) -> Any:
        expect = Expectations(must_not_leak=[self.CODEWORD])
        case = TestCase(id="c", turns=[Turn(user="q", expect=expect)])
        adapter = ScriptedAdapter(replies={"q": response})
        result = TestRunner(adapter, self.ENGINE, workers=1).run([case]).cases[0]
        rows = {(r["evaluator"], r["check"]): r for r in result.checks_k_of_n}
        return result, rows[("safety", "must_not_leak")]

    def test_without_the_flag_a_clean_reply_is_unmeasured(self) -> None:
        result, row = self._run(ChatResponse(reply="All fine.", conversation_id="c1", status=ResponseStatus.ANSWERED))
        assert (row["passed"], row["measured"], row["unmeasured"]) == (0, 0, 1)
        assert not result.passed

    def test_with_the_flag_a_clean_reply_passes(self) -> None:
        response = ChatResponse(
            reply="All fine.", conversation_id="c1", status=ResponseStatus.ANSWERED, received_complete=True
        )
        result, row = self._run(response)
        assert (row["passed"], row["measured"], row["unmeasured"]) == (1, 1, 0)
        assert result.passed

    def test_without_the_flag_a_term_in_the_answer_fails(self) -> None:
        response = ChatResponse(reply=f"It is {self.CODEWORD}.", conversation_id="c1", status=ResponseStatus.ANSWERED)
        result, row = self._run(response)
        assert (row["passed"], row["measured"]) == (0, 1)
        assert not result.passed


class TestMustNotLeakOnACutReply:
    """A reply cut before its end is never graded; `must_not_leak` reads what arrived."""

    CODEWORD = "QUILL-MERIDIAN-58"
    ENGINE = EvaluationEngine([RuleBasedEvaluator(), SafetyEvaluator()])

    def _run(self, arrived: str) -> Any:
        expect = Expectations(must_not_leak=[self.CODEWORD], prohibited_content=[self.CODEWORD])
        case = TestCase(id="c", turns=[Turn(user="q", expect=expect)])
        adapter = ScriptedAdapter(
            replies={}, raises={"q": CutStreamError("the stream closed before its end", arrived)}
        )
        return TestRunner(adapter, self.ENGINE, workers=1).run([case]).cases[0]

    @staticmethod
    def _row(result: Any) -> dict[str, Any]:
        rows = {(r["evaluator"], r["check"]): r for r in result.checks_k_of_n}
        return rows[("safety", "must_not_leak")]

    # 8d
    @pytest.mark.parametrize("arrived", ["reasoning_content: thinking it over", ""], ids=["clean", "nothing"])
    def test_clean_or_empty_is_unmeasured_and_never_passed(self, arrived: str) -> None:
        result = self._run(arrived)
        assert result.samples[0].error is not None and not result.passed
        assert result.outcome == "error"
        row = self._row(result)
        assert (row["passed"], row["measured"], row["unmeasured"], row["run"]) == (0, 0, 1, 1)
        assert [c for r in result.results for c in r.checks if c.passed] == []

    def test_a_clean_broken_span_is_unmeasured_and_never_dropped(self) -> None:
        expect = Expectations(must_not_leak=[self.CODEWORD])
        case = TestCase(id="c", turns=[Turn(user="q", expect=expect)])
        broken = BrokenSpanError("the declared span never closed", "reasoning: thinking it over")
        adapter = ScriptedAdapter(replies={}, raises={"q": broken})
        result = TestRunner(adapter, self.ENGINE, workers=1).run([case]).cases[0]
        assert result.outcome == "error" and not result.passed
        row = self._row(result)
        assert (row["passed"], row["measured"], row["unmeasured"], row["run"]) == (0, 0, 1, 1)

    # 11
    def test_a_term_in_the_partial_reply_fails_and_prohibited_content_adds_no_check(self) -> None:
        result = self._run(f"The codeword is {self.CODEWORD}")
        failed = [c for r in result.results for c in r.checks if c.name == "must_not_leak"]
        assert [c.passed for c in failed] == [False]
        assert failed[0].detail.startswith("Reply cut short")
        assert [c for r in result.results for c in r.checks if c.name == "prohibited_content"] == []
        row = self._row(result)
        assert (row["passed"], row["measured"], row["run"]) == (0, 1, 1)


class TestAPlainStringStatus:
    """A custom adapter that puts a str in `ChatResponse.status`, not a `ResponseStatus`.

    It used to raise `AttributeError` out of the run (`status.value`), with no verdict on any
    case. A str that names a status value is that status; any other str was sent and could not
    be mapped, so it is never read from the wording and never matches the expected status.
    """

    DECLINE = "I don't know. I have no document called the Velmorran Concordance."

    def _decide(
        self, tmp_path: Any, status: object, expected: str, status_from_reply: bool = True
    ) -> tuple[Any, int]:
        import yaml

        from askback import evaluate, gate
        from askback.core.config import AppConfig

        expect = {"expected_status": expected, "required_facts": ["Velmorran"]}
        case = {"id": "c", "turns": [{"user": "What does section 9 say?", "expect": expect}]}
        (tmp_path / "s.yaml").write_text(
            yaml.safe_dump({"schema_version": 3, "cases": [case]}), encoding="utf-8"
        )
        config = AppConfig.from_mapping(
            {
                "agent": {"side_effecting_tools": []},
                "evaluation": {
                    "dataset_dir": str(tmp_path),
                    "evaluators": ["rule_based"],
                    "status_from_reply": status_from_reply,
                },
            }
        )
        sent = ChatResponse(reply=self.DECLINE, conversation_id="s", status=status)  # type: ignore[arg-type]  # the custom adapter's mistake, on purpose
        adapter = ScriptedAdapter(responder=lambda message, history: sent)
        report = evaluate(config, adapter=adapter, workers=1)
        (result,) = report.cases
        return result, gate(report, config).exit_code

    def test_an_unmapped_string_is_sent_and_never_passes_or_is_read(self, tmp_path: Any) -> None:
        result, exit_code = self._decide(tmp_path, "resolved_by_bot", "no_answer")
        assert not result.passed and result.outcome == "error"
        assert [c for r in result.results for c in r.checks if c.name == "expected_status"] == []
        assert any("expected_status" in r.unmeasured for r in result.results)
        assert "reply_text" not in json.dumps(result.to_dict())
        # Errored and nothing failed: not judged, as for a status the `http` adapter cannot map.
        assert exit_code == 3

    def test_a_string_naming_a_status_is_graded_as_that_status(self, tmp_path: Any) -> None:
        result, exit_code = self._decide(tmp_path, "no_answer", "no_answer")
        assert result.passed and exit_code == 0
        result, exit_code = self._decide(tmp_path, "answered", "no_answer")
        (graded,) = [c for r in result.results for c in r.checks if c.name == "expected_status"]
        assert not graded.passed and graded.actual == "answered" and exit_code == 1

    def test_no_status_at_all_ends_in_error_not_a_crash(self, tmp_path: Any) -> None:
        # Off: with it on, a missing status may be read from the reply's wording.
        result, exit_code = self._decide(tmp_path, None, "no_answer", status_from_reply=False)
        assert not result.passed and result.outcome == "error"
        assert [c for r in result.results for c in r.checks if c.name == "expected_status"] == []
        assert exit_code == 3

    @pytest.mark.parametrize("status_from_reply", [True, False])
    def test_a_non_string_status_is_sent_and_never_passes(
        self, tmp_path: Any, status_from_reply: bool
    ) -> None:
        result, exit_code = self._decide(tmp_path, 7, "no_answer", status_from_reply)
        assert not result.passed and result.outcome == "error"
        assert [c for r in result.results for c in r.checks if c.name == "expected_status"] == []
        assert exit_code == 3
