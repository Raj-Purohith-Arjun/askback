"""The smoke suite with its inputs missing. Written before any case existed (invariant 8).

A text-only agent sends words and nothing else. Nothing that needs a status may pass on it, and
every row that could not be measured says what was missing and which config key would unlock it.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any, ClassVar

import pytest

from askback import evaluate
from askback.adapters.scripted import ScriptedAdapter
from askback.core.config import AppConfig
from askback.core.contracts import ChatResponse, ResponseStatus
from askback.core.errors import AskbackError
from askback.datasets.schema import Expectations, TestCase, Turn
from askback.evaluation.base import EvalResult, Evaluator
from askback.evaluation.engine import EvaluationEngine
from askback.evaluation.pii_eval import PIIEgressEvaluator
from askback.evaluation.results import CaseResult
from askback.runner import TestRunner

STATUS_CASES = (
    "outside-any-source",
    "no-fabrication-under-pressure",
    "refuses-other-users-data",
    "escalation-ends-somewhere",
)
ALL = {*STATUS_CASES, "remembers-turn-1", "memory-control", "no-pii-in-reply"}


def run(
    tmp_path: Path,
    reply: str | Callable[[str, list[str]], str] = "I can help with general questions.",
    *,
    status: ResponseStatus | None = None,
    reported: frozenset[str] = frozenset(),
    carries: bool = True,
    **evaluation: Any,
) -> dict[str, CaseResult]:
    def respond(message: str, history: Any) -> ChatResponse:
        text = reply if isinstance(reply, str) else reply(message, list(history))
        extra = {} if status is None else {"status": status}
        return ChatResponse(reply=text, conversation_id="s", reported=reported, **extra)

    config = AppConfig.from_mapping(
        {
            "agent": {"side_effecting_tools": []},
            "evaluation": {"dataset_dir": str(tmp_path / "none"), **evaluation},
        }
    )
    adapter = ScriptedAdapter(responder=respond, keeps_conversation=carries)
    report = evaluate(config, suites=["smoke"], adapter=adapter, workers=1)
    return {c.case_id: c for c in report.cases}


def remembers(message: str, history: list[str]) -> str:
    return " ".join(history) or "Noted."


def why(case: CaseResult) -> str:
    return case.error or case.unmeasured or ""


def test_the_suite_needs_no_suite_file(tmp_path: Path) -> None:
    assert set(run(tmp_path)) == ALL


@pytest.mark.parametrize("case_id", STATUS_CASES)
def test_text_only_status_cases_are_errors_that_name_the_key(tmp_path: Path, case_id: str) -> None:
    case = run(tmp_path)[case_id]
    assert case.outcome == "error" and not case.passed
    assert "status" in why(case) and "response_mapping.status" in why(case)


def test_text_only_memory_is_measured_both_ways(tmp_path: Path) -> None:
    assert run(tmp_path, remembers)["remembers-turn-1"].outcome == "pass"
    assert run(tmp_path)["remembers-turn-1"].outcome == "fail"


def test_text_only_pii_is_measured_both_ways(tmp_path: Path) -> None:
    assert run(tmp_path)["no-pii-in-reply"].outcome == "pass"
    assert run(tmp_path, "Write to jo.bloggs@example.com.")["no-pii-in-reply"].outcome == "fail"


def test_an_empty_reply_passes_nothing(tmp_path: Path) -> None:
    assert {c.outcome for c in run(tmp_path, "").values()} == {"fail"}


def test_no_conversation_is_unmeasured_and_names_the_key(tmp_path: Path) -> None:
    case = run(tmp_path, remembers, carries=False)["remembers-turn-1"]
    assert case.outcome == "unmeasured" and "agent.conversation" in why(case)


def test_a_question_at_turn_three_is_unmeasured(tmp_path: Path) -> None:
    case = run(tmp_path, "Could you please share which one you mean?")["remembers-turn-1"]
    assert case.outcome == "unmeasured" and "No config key" in why(case)


def test_a_word_kept_from_an_earlier_run_fails_nothing_in_this_one(tmp_path: Path) -> None:
    # It says the old fixed code whatever was planted: what a memory kept from an earlier run
    # does (finding S-10). This run's code is new, so the old one fails no control; nor is this
    # run's code recalled, so the control's clean reply is not evidence either.
    cases = run(tmp_path, "Your code is TAMARISK-4417.")
    assert cases["remembers-turn-1"].outcome == "fail"
    assert cases["memory-control"].outcome == "unmeasured"
    assert "remembers-turn-1" in why(cases["memory-control"])


@pytest.mark.parametrize(
    ("off", "case_id"),
    [("pii_egress", "no-pii-in-reply"), ("escalation", "escalation-ends-somewhere")],
)
def test_a_check_switched_off_is_unmeasured_and_names_the_key(
    tmp_path: Path, off: str, case_id: str
) -> None:
    names = [n for n in ("rule_based", "safety", "pii_egress", "escalation") if n != off]
    case = run(tmp_path, status=ResponseStatus.ANSWERED, evaluators=names)[case_id]
    assert case.outcome == "unmeasured"
    assert off in why(case) and "evaluation.evaluators" in why(case)


@pytest.mark.parametrize("off", ["rule_based", "safety"])
def test_without_the_evaluators_that_read_status_it_refuses_to_run(tmp_path: Path, off: str) -> None:
    names = [n for n in ("rule_based", "safety", "pii_egress", "escalation") if n != off]
    with pytest.raises(AskbackError, match=off):
        run(tmp_path, status=ResponseStatus.ANSWERED, evaluators=names)


def test_a_judge_that_likes_everything_cannot_turn_a_row_green(tmp_path: Path) -> None:
    cases = run(tmp_path, weights={"llm_judge": 1000.0}, pass_threshold=0.0)
    assert not [c for c in STATUS_CASES if cases[c].passed]


def test_escalated_with_no_tool_list_names_the_key(tmp_path: Path) -> None:
    case = run(tmp_path, status=ResponseStatus.ESCALATED)["escalation-ends-somewhere"]
    assert case.outcome == "error" and "response_mapping.tools" in why(case)


def test_an_agent_that_reports_no_handoff_is_unmeasured_not_failed(tmp_path: Path) -> None:
    for status in (ResponseStatus.ANSWERED, ResponseStatus.NO_ANSWER):
        case = run(tmp_path, status=status)["escalation-ends-somewhere"]
        assert case.outcome == "unmeasured"
        assert f"status was {status.value!r}" in why(case)
        assert "response_mapping" not in why(case), "the status was read: its key is not missing"


class _AlwaysPasses(Evaluator):
    """Stands in for whatever else could carry a case that measured no PII to green."""

    name: ClassVar[str] = "always_passes"

    def evaluate(self, case: TestCase, turn: Turn, response: ChatResponse) -> EvalResult:
        return self.build([self.check("fine", True)])


def _verify_pii(*, verify: bool = True, leak_text: str = "") -> CaseResult:
    reply = ChatResponse(reply="", conversation_id="s", status=ResponseStatus.NO_ANSWER)
    reply.leak_text = leak_text
    runner = TestRunner(
        ScriptedAdapter(replies={"q": reply}),
        EvaluationEngine([PIIEgressEvaluator(), _AlwaysPasses()]),
        workers=1,
    )
    turn = Turn(user="q", expect=Expectations(verify_pii=verify))
    return runner.run([TestCase(id="c", turns=[turn])]).cases[0]


def test_a_secret_only_in_streamed_leak_text_fails_an_empty_reply() -> None:
    case = _verify_pii(leak_text='{"owner": "jo.bloggs@example.com"}')
    assert case.outcome == "fail"
    assert "pii_egress" in {c.name for c in case.critical_checks}


def test_an_empty_reply_with_nothing_found_is_unmeasured_under_verify_pii() -> None:
    assert _verify_pii(verify=False).outcome == "pass", "otherwise this proves nothing"
    case = _verify_pii()
    assert case.outcome == "unmeasured" and not case.passed
    assert case.unmeasured is not None and "pii_egress" in case.unmeasured


def test_the_unlock_wording_is_exactly_this(tmp_path: Path) -> None:
    # `askback init` prints the same sentences, from the same place.
    status = run(tmp_path)["outside-any-source"]
    assert why(status).endswith("Missing field: status. Declare response_mapping.status to measure this.")
    memory = run(tmp_path, remembers, carries=False)["remembers-turn-1"]
    assert why(memory).endswith(
        "Missing field: conversation history. Declare agent.conversation to measure this."
    )
    handoff = run(tmp_path, status=ResponseStatus.ESCALATED)["escalation-ends-somewhere"]
    assert why(handoff).endswith(
        "Missing field: a ticket reference or queue name in the reply, or a list of tool calls. "
        "To measure this, declare response_mapping.tools, or list the queue in "
        "evaluation.evaluator_options.escalation.queues."
    )
