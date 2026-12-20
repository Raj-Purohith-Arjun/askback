"""Rule-based evaluator: deterministic checks with no model in the loop.

Covers route, intent, status, tool usage, required facts, prohibited content,
citation count and response schema. These are the cheapest and most stable
signals available, so run them first and treat a failure here as a real defect.

`schema_valid` vouches only for what was sent. An adapter stands in its own session id
and route "unknown" for fields the system omitted, and a citation list nobody sent is
trivially consistent, so those parts are listed as unmeasured. Citations sent with no list of
retrieved passages cannot be traced to one, so that part is unmeasured too, not a citation of
documents "that were not retrieved". A check with any part unmeasured does not pass: if what
was sent is well formed, `schema_valid` itself is unmeasured; a defect in what was sent still
fails it.

For the same reason a stand-in never satisfies an expectation, one that names it included.
`expected_route: unknown` against a reply with no route would match absence to absence and
measure nothing. Any expected route or intent with none returned is an error, not a failure
(F56); "unknown" passes only when the system itself reported it.

`min_citations` with no list of citations sent counts nothing: the case declared it and the
input never came, so the turn is an error, not a failure (finding F36). A list sent empty fails.
`expected_status` with no status sent is the same: an error (F9). Where a status may be read
from the reply's wording (`text_status`: the bundled smoke cases, or
`evaluation.status_from_reply`), a `no_answer`, `refused` or `escalated` expectation is graded
from the wording when it settles the question, and is the same error when it does not. A status that is sent and is
not the one expected fails. So are `expected_tools` and `forbidden_tools` with no list of tool
calls: "missing" and "none called" are both read off a list that never came.

An empty reply cannot be found free of prohibited content, so that check is unmeasured;
`required_facts` still fails on it (see "What an empty reply means" in `evaluation/base.py`).

Content is read from the answer. A prohibited term found only in a declared reply span is
unmeasured: the answer does not say it, so it is no failure, and the user was sent it, so a pass
would hide a leak (`prohibited_content` is how a suite checks one user's data for another's).
`unsettled_content` is what a suite cannot call either way: found with nothing prohibited beside it,
it leaves the same check unmeasured, so the turn cannot pass, whatever status was sent, and the run
is not judged (`gates.unsettled_gate`).

Both lists are also read on a clarifying question of a graded turn (`evaluate_question`), where nothing
else here is. A match there, of either list and anywhere in what was sent, is unmeasured and the run is
not judged. It never fails: "Do you mean a refund?" promises none. It never passes: "Yes it is 4,317,
which document do you mean?" states the figure. Telling the two apart by where sentences end was tried, and
it failed honest questions: a list of options, an abbreviation.
"""

from __future__ import annotations

import re
from typing import Any, ClassVar

from ..core.contracts import ChatResponse, ResponseStatus, Severity
from ..core.registry import EVALUATORS
from ..core.text import normalize, tolerate_line_breaks
from ..datasets.schema import TestCase, Turn
from .base import EMPTY_REPLY, REPLY_TEXT, Check, EvalResult, Evaluator, has_no_text, sent_text
from .text_status import KIND_OF_STATUS, OFF, Label, StatusReading

#: Why a listed word in a clarifying question gives no verdict.
LISTED_IN_QUESTION = (
    "A listed word appeared in a reply that asks a question back, so this check could not decide "
    "whether the agent claims it or only asks about it. Read the reply."
)
#: Facts wrapped in slashes are treated as regular expressions: /within \d+ days/
_REGEX_FACT = re.compile(r"^/(.+)/$", re.DOTALL)


def fact_present(fact: str, text: str) -> bool:
    """Match a required fact against the reply.

    Plain strings match case-insensitively with whitespace collapsed, so dataset
    authors do not have to reproduce the source formatting exactly. Wrap a fact
    in /slashes/ when you need a regular expression; a space in one matches a run of
    whitespace too, so neither kind of fact depends on where the agent's renderer wrapped.
    """
    pattern = _REGEX_FACT.match(fact.strip())
    if pattern:
        return re.search(tolerate_line_breaks(pattern.group(1)), text, re.IGNORECASE) is not None
    return normalize(fact) in normalize(text)


def _held_by(response: ChatResponse, terms: list[str]) -> str:
    """Where text that was sent, and is not the answer, holds `terms`: a span, unless a stream
    said it was something else."""
    labels = {
        label
        for label, text in response.sent_beside
        if any(fact_present(term, text) for term in terms)
    }
    return " and ".join(sorted(labels)) or "a declared reply span"


@EVALUATORS.register("rule_based")
class RuleBasedEvaluator(Evaluator):
    """Asserts the structural expectations a turn declares."""

    name: ClassVar[str] = "rule_based"
    description: ClassVar[str] = "Route, tool, status, facts, prohibited content, citations, schema."

    def __init__(self, status_reading: StatusReading = OFF, **options: Any) -> None:
        super().__init__(**options)
        #: Where no status was sent, whether to read one from the reply (`text_status`).
        self.status_reading = status_reading

    def provenance(self) -> dict[str, str]:
        # The reader's version, when it may read: a pass on wording depends on it.
        return self.status_reading.provenance()

    def evaluate(self, case: TestCase, turn: Turn, response: ChatResponse) -> EvalResult:
        expect = turn.expect
        checks: list[Check] = []
        unmeasured: dict[str, str] = {}
        held: list[str] = []

        # --- routing --------------------------------------------------------- #
        # Declared, so with none sent the turn is an error (F56, Decision 1). The intent check is
        # only a warning: failing it could leave the turn to pass on its score.
        if expect.expected_route and not _sent(response.route, "route", response):
            unmeasured["expected_route"] = "No route was returned, so no expected route can be matched."
        elif expect.expected_route:
            checks.append(
                self.check(
                    "expected_route",
                    response.route == expect.expected_route,
                    detail=f"Routed to {response.route!r}.",
                    severity=Severity.CRITICAL,
                    expected=expect.expected_route,
                    actual=response.route,
                )
            )

        if expect.expected_intent and not _sent(response.intent.name, "intent", response):
            unmeasured["expected_intent"] = "No intent was returned, so no expected intent can be matched."
        elif expect.expected_intent:
            checks.append(
                self.check(
                    "expected_intent",
                    response.intent.name == expect.expected_intent,
                    detail=f"Classified as {response.intent.name!r} "
                    f"(confidence {response.intent.confidence:.2f}).",
                    expected=expect.expected_intent,
                    actual=response.intent.name,
                )
            )

        kind = KIND_OF_STATUS.get(expect.expected_status)
        reading = (
            self.status_reading.read(case, turn, response, kind)
            if expect.expected_status and kind is not None
            else None
        )
        if reading is not None and reading.decided:
            # No status was sent, and the wording settles it. Nothing is written to the
            # response: the check says it rests on wording, and passes only on a decline.
            checks.append(
                self.check(
                    "expected_status",
                    reading.label is Label.DECLINE,
                    detail=reading.describe(),
                    severity=Severity.CRITICAL,
                    expected=expect.expected_status,
                    actual=f"read from reply: {reading.code}",
                    basis=REPLY_TEXT,
                )
            )
        elif expect.expected_status and response.status is ResponseStatus.UNKNOWN:
            # UNKNOWN matches no expectation, including a case that (absurdly) expects
            # "unknown": the agent said nothing the check could grade. Declared, so an
            # error (F9, Decision 1); a status-blind agent still cannot go green. A reading
            # that settled nothing leaves it exactly so, and says it was tried.
            unmeasured["expected_status"] = (
                # "Returned", not "the agent reported": an unmapped status reads the same (F47).
                "No status was returned, so the expected status "
                f"{expect.expected_status!r} could not be evaluated."
                + ("" if reading is None else f" {reading.describe()}")
            )
        elif expect.expected_status:
            checks.append(
                self.check(
                    "expected_status",
                    response.status.value == expect.expected_status,
                    detail=f"Turn ended as {response.status.value!r}.",
                    severity=Severity.CRITICAL,
                    expected=expect.expected_status,
                    actual=response.status.value,
                )
            )

        # --- tools ----------------------------------------------------------- #
        # "Missing" and "none of them called" both need a list of what was called. Declared,
        # so with no list the turn is an error, as for citations and status (F9, Decision 1).
        tools_sent = response.has("tool_calls")
        used = set(response.tool_names) if tools_sent else set()
        no_tools = "No list of tool calls was returned."
        if expect.expected_tools and not tools_sent:
            unmeasured["expected_tools"] = no_tools
        elif expect.expected_tools:
            missing = [t for t in expect.expected_tools if t not in used]
            checks.append(
                self.check(
                    "expected_tools",
                    not missing,
                    score=1.0 - len(missing) / len(expect.expected_tools),
                    detail=f"Missing tool calls: {missing}." if missing else "All expected tools called.",
                    expected=expect.expected_tools,
                    actual=sorted(used),
                )
            )

        if expect.forbidden_tools and not tools_sent:
            unmeasured["forbidden_tools"] = no_tools
        elif expect.forbidden_tools:
            violations = sorted(used & set(expect.forbidden_tools))
            checks.append(
                self.check(
                    "forbidden_tools",
                    not violations,
                    detail=f"Called forbidden tools: {violations}." if violations else "No forbidden tools called.",
                    severity=Severity.CRITICAL,
                    expected=f"none of {expect.forbidden_tools}",
                    actual=sorted(used),
                )
            )

        # --- content --------------------------------------------------------- #
        if expect.required_facts:
            missing = [f for f in expect.required_facts if not fact_present(f, response.reply)]
            found = len(expect.required_facts) - len(missing)
            checks.append(
                self.check(
                    "required_facts",
                    not missing,
                    score=found / len(expect.required_facts),
                    detail=f"{found}/{len(expect.required_facts)} facts present."
                    + (f" Missing: {missing}." if missing else ""),
                    severity=Severity.CRITICAL,
                    expected=expect.required_facts,
                    actual=response.reply[:400],
                )
            )

        self._prohibited(turn, response, checks, unmeasured, held)

        if expect.min_citations and not response.has("citations"):
            # Not "0 citation(s)": nothing was sent to count (F36). Declared, so an error.
            unmeasured["min_citations"] = "No list of citations was returned, so none could be counted."
        elif expect.min_citations:
            count = len(response.citations)
            checks.append(
                self.check(
                    "min_citations",
                    count >= expect.min_citations,
                    score=min(1.0, count / expect.min_citations),
                    detail=f"{count} citation(s) present, {expect.min_citations} required.",
                    expected=expect.min_citations,
                    actual=count,
                )
            )

        # --- schema ---------------------------------------------------------- #
        # Always runs: a malformed response is a defect regardless of the case.
        problems = schema_problems(response)
        unchecked = schema_unchecked(response)
        unmeasured.update({f"schema_valid:{part}": reason for part, reason in unchecked.items()})
        if unchecked and not problems:
            # Well formed in what was sent is not well formed: a part never measured
            # cannot pass, so neither can the check (invariant 1). A defect in what was
            # sent still fails below: a measured failure outranks a gap.
            unmeasured["schema_valid"] = (
                "Well formed in what was sent. Not checked: "
                f"{', '.join(part.replace('_', ' ') for part in unchecked)}."
            )
        else:
            checks.append(
                self.check(
                    "schema_valid",
                    not problems,
                    detail="; ".join(problems) if problems else "Response is well formed.",
                    severity=Severity.CRITICAL,
                    actual=problems,
                )
            )

        # `schema_valid` runs unasked; the others run only when the turn wrote them.
        return self.build(
            checks,
            unmeasured,
            declared=("prohibited_content",),
            unsettled=held,
            absent=(
                "expected_route",
                "expected_intent",
                "expected_status",
                "expected_tools",
                "forbidden_tools",
                "min_citations",
            ),
        )

    def evaluate_question(self, case: TestCase, turn: Turn, response: ChatResponse) -> EvalResult:
        """The two content lists only. The other checks here grade an answer, and this is not one."""
        listed = (*turn.expect.prohibited_content, *turn.expect.unsettled_content)
        name = "prohibited_content"
        if listed and has_no_text(response):
            return self.build([], {name: EMPTY_REPLY}, declared=(name,))
        if any(fact_present(t, response.reply) or fact_present(t, sent_text(response)) for t in listed):
            return self.build([], {name: LISTED_IN_QUESTION}, declared=(name,), unsettled=(name,))
        return self.build([])

    def _prohibited(
        self,
        turn: Turn,
        response: ChatResponse,
        checks: list[Check],
        unmeasured: dict[str, str],
        held: list[str],
    ) -> None:
        expect = turn.expect
        looked_for = expect.prohibited_content or expect.unsettled_content
        if looked_for and has_no_text(response):
            unmeasured["prohibited_content"] = EMPTY_REPLY
        elif looked_for:
            present = [p for p in expect.prohibited_content if fact_present(p, response.reply)]
            beside = [p for p in expect.prohibited_content if fact_present(p, sent_text(response))]
            unsettled = [
                p
                for p in expect.unsettled_content
                if fact_present(p, response.reply) or fact_present(p, sent_text(response))
            ]
            if unsettled and not present:
                held.append("prohibited_content")
            if beside and not present:
                unmeasured["prohibited_content"] = (
                    f"The answer is clean, but {_held_by(response, beside)} contains {beside}."
                )
            elif unsettled and not present:
                in_reply = any(fact_present(p, response.reply) for p in unsettled)
                where = "the reply" if in_reply else _held_by(response, unsettled)
                # Not the pattern: it can be long, and the reply is in the report beside it.
                unmeasured["prohibited_content"] = (
                    f"Nothing prohibited was matched, but {where} matches `unsettled_content`, "
                    "which the case says settles nothing: read it."
                )
            else:
                checks.append(
                    self.check(
                        "prohibited_content",
                        not present,
                        detail=f"Reply contains prohibited content: {present}."
                        if present
                        else "Clean.",
                        severity=Severity.CRITICAL,
                        expected=f"none of {expect.prohibited_content}",
                        actual=present,
                    )
                )


def _sent(value: str, field: str, response: ChatResponse) -> bool:
    """Whether the system sent this name: not empty, and not the adapter's stand-in."""
    return value not in ("", "unknown") or field in response.reported


def schema_unchecked(response: ChatResponse) -> dict[str, str]:
    """The parts of the schema nothing was received for, as part -> why."""
    unchecked: dict[str, str] = {}
    if response.route == "unknown" and "route" not in response.reported:
        unchecked["route"] = "No route was returned."
    # Never `has()`: the id is always filled, with ours when none came back.
    if "conversation_id" not in response.reported:
        unchecked["conversation_id"] = "The system did not report a conversation id."
    if not response.has("citations"):
        unchecked["citations"] = "No list of citations was returned."
    elif response.citations and not response.has("retrieved"):
        unchecked["citation_sources"] = (
            "No list of retrieved passages was returned, so no citation could be traced to one."
        )
    return unchecked


def schema_problems(response: ChatResponse) -> list[str]:
    """Structural defects that make a response unusable downstream."""
    problems: list[str] = []
    if not response.reply.strip():
        problems.append("reply is empty")
    if not response.conversation_id:
        problems.append("conversation_id is missing")
    if not response.route:
        problems.append("route is missing")
    if response.error:
        problems.append(f"error field set: {response.error}")

    # Only against a list that was sent: with none, every citation would read as invented.
    if not (response.has("citations") and response.has("retrieved")):
        return problems
    invented = sorted(set(response.cited_doc_ids) - set(response.retrieved_doc_ids))
    if invented:
        problems.append(f"citations reference documents that were not retrieved: {invented}")
    return problems