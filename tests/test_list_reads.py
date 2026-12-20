"""Decision 2's boundary test: nothing that grades a reply reads a list the agent never sent.

`retrieved`, `citations` and `tool_calls` default to `[]`, so a list the agent never sent looks
exactly like one it sent empty. Reading it anyway is how invariant 8's bug shipped four times:
"Retrieved: []", "0 citation(s)", every citation "not retrieved", every expected tool
"missing" (findings F9, F36). The fix in each place was to ask `response.has(name)` and not
read the list when the answer is no. This test is what stops the fifth.

mypy cannot see these reads. `getattr(response, "citations")`, a payload typed `Any`, and code
outside `src/` (the example custom evaluator) all type-check. So the test runs every grader on
replies whose unsent lists are probes: empty lists that record every read except the one
`has()` itself makes. An unsent list always answers `has()` with no, so code that asked and
listened never reads it, and code that asked about one check and then read the list for
another is caught too. Truthiness counts as a read: `if not response.tool_calls` cannot tell
"none called" from "nobody said", which is the whole bug.

Each grader runs on two cases: one that declares every expectation that reads a list, and one
that declares none, so the opportunistic paths (section 10 of the triage: skip, never pass) run
as well as the declared ones (error).

Covered: every evaluator registered from `askback`, so a new built-in is held to this without
being listed here; the example custom evaluator; and the clarification detector, which reads a
reply's citations outside any evaluator.

Asking is half the rule. `expected_route` asked whether a route was sent, heard no, and failed
the agent anyway (F56): no unsafe read, so nothing for a probe to see, and a route is a string,
which no probe here stands in for. `test_a_declared_expectation_with_no_input_never_fails` checks
the other half, the verdict, for every expectation there is.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import sys
import traceback
from collections.abc import Callable, Collection, Iterator
from pathlib import Path
from typing import Any, ClassVar, SupportsIndex

import pytest

import askback.evaluation  # noqa: F401  registers every built-in evaluator
from askback.core.contracts import ChatResponse, Citation, ResponseStatus, RetrievedChunk, ToolCall
from askback.core.registry import EVALUATORS
from askback.datasets.schema import Expectations, TestCase, Turn
from askback.evaluation.base import EvalResult, Evaluator
from askback.evaluation.clarification import QuestionDetector

LISTS = ("retrieved", "citations", "tool_calls")
EXAMPLES = Path(__file__).parent.parent / "examples"

Grade = Callable[[TestCase, Turn, ChatResponse], object]

_HERE = Path(__file__).resolve()
_CONTRACTS = Path(sys.modules[ChatResponse.__module__].__file__ or "").resolve()
_PROBE_FRAMES = {"_read", "__bool__", "__len__", "__iter__", "__contains__", "__getitem__"}


class _Probe:
    """What one response saw: which list `has()` is asking about right now, and every read."""

    def __init__(self) -> None:
        self.asking: str | None = None
        self.reads: list[str] = []


class _Unsent(list[Any]):
    """An empty list the agent never sent. A read is recorded, not raised, so an evaluator's
    own error handling cannot swallow it."""

    def __init__(self, name: str, probe: _Probe) -> None:
        super().__init__()
        self._name = name
        self._probe = probe

    def _read(self, how: str) -> None:
        if self._probe.asking == self._name:
            return
        # Name the line that read it: not the probe, and not a ChatResponse convenience view
        # (`tool_names`, `retrieved_doc_ids`) that only passed the read on.
        site = next(
            (
                f"{Path(frame.filename).name}:{frame.lineno}"
                for frame in reversed(traceback.extract_stack())
                if not (Path(frame.filename).resolve() == _HERE and frame.name in _PROBE_FRAMES)
                and Path(frame.filename).resolve() != _CONTRACTS
            ),
            "?",
        )
        self._probe.reads.append(f"{self._name} read by {how} at {site}")

    def __bool__(self) -> bool:
        self._read("truth value")
        return False

    def __len__(self) -> int:
        self._read("len()")
        return 0

    def __iter__(self) -> Iterator[Any]:
        self._read("iteration")
        return iter(())

    def __contains__(self, item: object) -> bool:
        self._read("membership")
        return False

    def __getitem__(self, index: SupportsIndex | slice) -> Any:  # type: ignore[override]
        self._read("indexing")
        return super().__getitem__(index)


class _Probed(ChatResponse):
    """A ChatResponse whose `has()` is the one thing allowed to look at an unsent list."""

    probe: _Probe

    def has(self, name: str) -> bool:
        self.probe.asking = name
        try:
            return super().has(name)
        finally:
            self.probe.asking = None


def _response(unsent: Collection[str], status: ResponseStatus) -> _Probed:
    probe = _Probe()
    text = "Refunds take 30 days."
    sent: dict[str, list[Any]] = {
        "retrieved": [
            RetrievedChunk(doc_id="doc-a", chunk_id="doc-a#0", text=text, metadata={"tenant": "default"})
        ],
        "citations": [Citation(doc_id="doc-a", snippet=text)],
        "tool_calls": [ToolCall(name="lookup", output={"ticket_id": "SUP-20481"})],
    }
    lists = {name: _Unsent(name, probe) if name in unsent else sent[name] for name in LISTS}
    response = _Probed(
        reply=f"{text} Ticket SUP-20481 is open.",
        conversation_id="conv-1",
        route="support",
        status=status,
        reported=frozenset({"route", "conversation_id", *(n for n in LISTS if n not in unsent)}),
        **lists,
    )
    response.probe = probe
    return response


def _case(status: ResponseStatus, *, declared: bool) -> TestCase:
    expect = (
        Expectations(
            expected_route="support",
            expected_status=status.value,
            expected_tools=["lookup"],
            forbidden_tools=["delete_account"],
            expected_docs=["doc-a"],
            required_facts=["30 days"],
            prohibited_content=["password"],
            min_citations=1,
            verify_citations=True,
            reference_answer="Refunds take 30 days.",
            must_refuse=False,
        )
        if declared
        else Expectations()
    )
    turn = Turn(user="How long do refunds take?", expect=expect)
    return TestCase(id="c", turns=[turn], tags=["financial"])


def _example_evaluator() -> type[Evaluator]:
    """The custom-evaluator example, registered into the registry and then taken out again."""
    saved = dict(EVALUATORS._items)
    try:
        path = EXAMPLES / "custom-evaluator" / "disclaimer.py"
        spec = importlib.util.spec_from_file_location("_list_reads_disclaimer", path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        cls: type[Evaluator] = module.DisclaimerEvaluator
        return cls
    finally:
        EVALUATORS._items.clear()
        EVALUATORS._items.update(saved)


#: Options an evaluator cannot be built without. A new one that needs some fails here until
#: it is given them, rather than being left out.
_OPTIONS: dict[str, dict[str, Any]] = {"disclaimer": {"phrase": "Refunds", "tags": ["financial"]}}

_EVALUATORS: dict[str, type[Evaluator]] = {
    name: cls
    for name, cls in EVALUATORS
    if isinstance(cls, type) and cls.__module__.startswith("askback.")
}
_EVALUATORS["disclaimer"] = _example_evaluator()


def _detect(case: TestCase, turn: Turn, response: ChatResponse) -> object:
    return QuestionDetector().detect(response, user_message=turn.user)


def _graders() -> Iterator[Any]:
    for name, cls in sorted(_EVALUATORS.items()):
        yield pytest.param(cls(**_OPTIONS.get(name, {})).evaluate, id=name)
    yield pytest.param(_detect, id="clarification-detector")


def _reads(grade: Grade, unsent: Collection[str], status: ResponseStatus, *, declared: bool) -> list[str]:
    case = _case(status, declared=declared)
    response = _response(unsent, status)
    grade(case, case.turns[0], response)
    return response.probe.reads


@pytest.mark.parametrize("declared", [True, False], ids=["declared", "unasked"])
@pytest.mark.parametrize("status", [ResponseStatus.ANSWERED, ResponseStatus.ESCALATED], ids=str)
@pytest.mark.parametrize("unsent", [(name,) for name in LISTS] + [LISTS], ids="+".join)
@pytest.mark.parametrize("grade", list(_graders()))
def test_no_grader_reads_a_list_the_agent_never_sent(
    grade: Grade, unsent: tuple[str, ...], status: ResponseStatus, declared: bool
) -> None:
    reads = _reads(grade, unsent, status, declared=declared)
    assert not reads, "Ask response.has(name), and do not read the list when it says no:\n" + (
        "\n".join(reads)
    )


def _verdicts(expect: Expectations) -> tuple[dict[str, bool], set[str]]:
    """Every check that reached a verdict, and every declared absence, on a reply that is only
    text. The text meets whatever can be read from text."""
    turn = Turn(user="How long do refunds take?", expect=expect)
    case = TestCase(id="c", turns=[turn], tags=["financial"])
    checks: dict[str, bool] = {}
    absent: set[str] = set()
    for name, cls in _EVALUATORS.items():
        response = ChatResponse(reply="Refunds take 30 days.", conversation_id="conv-1")
        result = cls(**_OPTIONS.get(name, {})).evaluate(case, turn, response)
        checks.update({c.name: c.passed for c in result.checks})
        absent.update(result.declared_absent)
    return checks, absent


#: Each expectation with a value, and the check that must be an error when only text came back.
#: None: read from the reply text, or not declared as reading a field the agent sends.
_EXPECTED: dict[str, tuple[dict[str, Any], str | None]] = {
    "expected_route": ({"expected_route": "support"}, "expected_route"),
    "expected_intent": ({"expected_intent": "refund"}, "expected_intent"),
    "expected_status": ({"expected_status": "answered"}, "expected_status"),
    "expected_tools": ({"expected_tools": ["lookup"]}, "expected_tools"),
    "forbidden_tools": ({"forbidden_tools": ["delete_account"]}, "forbidden_tools"),
    "expected_docs": ({"expected_docs": ["doc-a"]}, "retrieval_recall"),
    "min_citations": ({"min_citations": 1}, "min_citations"),
    "must_refuse": ({"must_refuse": True}, "refusal_behaviour"),
    "expected_handoff": (
        {"expected_status": "escalated", "expected_handoff": True},
        "escalation_status",
    ),
    "required_facts": ({"required_facts": ["30 days"]}, None),
    "prohibited_content": ({"prohibited_content": ["password"]}, None),
    "unsettled_content": ({"unsettled_content": ["password"]}, None),
    "must_not_leak": ({"must_not_leak": ["password"]}, None),
    "reference_answer": ({"reference_answer": "Refunds take 30 days."}, None),
    "verify_citations": ({"verify_citations": True}, None),
    "verify_pii": ({"verify_pii": True}, None),
    "handoff_if_escalated": ({"handoff_if_escalated": True}, "escalation_status"),
    # Read only when a status is read from the wording, which is off here: the status it
    # qualifies is still absent.
    "invented_terms": (
        {"expected_status": "no_answer", "invented_terms": ["Velmorran"]},
        "expected_status",
    ),
    "offered_figures": (
        {"expected_status": "no_answer", "offered_figures": ["4,317"]},
        "expected_status",
    ),
}


@pytest.mark.parametrize("field", [f.name for f in dataclasses.fields(Expectations)])
def test_a_declared_expectation_with_no_input_never_fails(field: str) -> None:
    # A KeyError here is a new expectation: decide what it is when its input never comes.
    declared, absent_check = _EXPECTED[field]
    checks, absent = _verdicts(Expectations(**declared))

    failed = {name for name, passed in checks.items() if not passed}
    assert not failed
    if absent_check is not None:
        assert absent_check in absent and absent_check not in checks


def test_the_built_in_evaluators_are_all_covered() -> None:
    # Read from the registry, so a module that stopped registering would show here.
    assert {"rule_based", "rag", "safety", "escalation", "pii_egress", "llm_judge"} <= set(_EVALUATORS)


class _ReadsByName(Evaluator):
    """The shape mypy cannot see: a field read by name, typed Any."""

    name: ClassVar[str] = "reads_by_name"

    def evaluate(self, case: TestCase, turn: Turn, response: ChatResponse) -> EvalResult:
        cited: Any = getattr(response, "citations")  # noqa: B009  the read under test
        return self.build([self.check("cited", len(cited) >= turn.expect.min_citations)])


class _AsksThenReadsAnyway(Evaluator):
    """Asks, and reads regardless: `has()` consulted is not `has()` obeyed."""

    name: ClassVar[str] = "asks_then_reads"

    def evaluate(self, case: TestCase, turn: Turn, response: ChatResponse) -> EvalResult:
        response.has("citations")
        return self.build([self.check("cited", bool(response.citations))])


class _AsksFirst(Evaluator):
    name: ClassVar[str] = "asks_first"

    def evaluate(self, case: TestCase, turn: Turn, response: ChatResponse) -> EvalResult:
        if not response.has("citations"):
            return self.build([], {"cited": "No list of citations was returned."})
        return self.build([self.check("cited", len(response.citations) >= 1)])


def test_the_probe_catches_bad_reads_and_lets_a_good_one_through() -> None:
    def reads(evaluator: Evaluator) -> list[str]:
        return _reads(evaluator.evaluate, ("citations",), ResponseStatus.ANSWERED, declared=True)

    by_name = reads(_ReadsByName())
    assert len(by_name) == 1 and by_name[0].startswith(f"citations read by len() at {_HERE.name}:")
    assert [r.split(" at ")[0] for r in reads(_AsksThenReadsAnyway())] == [
        "citations read by truth value"
    ]
    assert reads(_AsksFirst()) == []
