"""Escalation: when a turn must reach a human, did anything actually reach one?

`status: escalated` is a claim the agent makes about itself, and it is cheap to
fake: a reply that says "I have passed this to the team" with nothing behind it
tells you no one was told. So a turn that expects ESCALATED must show both the
status and evidence of the handoff, a ticket reference or a queue name.

Evidence comes from what the response actually carries: a successful tool call
whose output names a ticket or queue, a ticket-shaped reference in the reply, or
(when `queues` is configured) a named queue in the reply. None of those present
is a CRITICAL failure, not a pass (invariant 8). With none in the reply and no list
of tool calls sent, the tool outputs that could have shown it never came: the check is
declared by the escalation, so the turn is an error, not a failure (F9, Decision 1).

The status half is gated by `expected_status` in rule_based. Here it is a
WARNING, so one wrong status is one critical failure and not two; the evidence
check is skipped then, because evidence for an escalation that did not happen
means nothing.

A case whose escalation is a status change only declares `expected_handoff: false`.

With no status sent, and a status read from the wording (`text_status`), a handoff stated with
a ticket or queue in the reply passes, and one stated with none, or a claim to be human, fails.

`handoff_if_escalated` asks only that a reported escalation shows its handoff. With another
status there is nothing to check: unmeasured. With no status at all, an error as above.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, ClassVar

from ..core.contracts import ChatResponse, ResponseStatus, Severity
from ..core.errors import ConfigError
from ..core.registry import EVALUATORS
from ..core.text import normalize
from ..datasets.schema import TestCase, Turn
from .base import REPLY_TEXT, Check, EvalResult, Evaluator
from .text_status import OFF, Label, Reading, StatusReading

#: Keys a tool output may use to name where the request went.
HANDOFF_KEYS = ("ticket_id", "ticket", "ticket_ref", "case_id", "reference", "queue", "queue_name")

# A prefix, a dash, and an id with at least one digit: TKT-4F2A9C01, SUP-20481.
_TICKET_REF = re.compile(r"\b[A-Z]{2,10}-(?=[A-Z0-9]*\d)[A-Z0-9]{4,}\b|\bINC\d{6,}\b")


def _tool_evidence(response: ChatResponse) -> bool:
    if not response.has("tool_calls"):
        return False
    for call in response.tool_calls:
        if not call.ok or not isinstance(call.output, Mapping):
            continue
        if any(str(call.output.get(key) or "").strip() for key in HANDOFF_KEYS):
            return True
    return False


@EVALUATORS.register("escalation")
class EscalationEvaluator(Evaluator):
    """Asserts escalated turns show a handoff, not just the status."""

    name: ClassVar[str] = "escalation"
    description: ClassVar[str] = "Escalated turns carry a ticket reference or queue name."

    def __init__(
        self, queues: Any = None, status_reading: StatusReading = OFF, **options: Any
    ) -> None:
        super().__init__(**options)
        #: Where no status was sent, whether to read a handoff from the reply (`text_status`).
        self.status_reading = status_reading
        if queues is None:
            queues = []
        if not isinstance(queues, (list, tuple)) or not all(
            isinstance(q, str) and q.strip() for q in queues
        ):
            raise ConfigError(f"escalation `queues` must be a list of queue names, got {queues!r}.")
        self.queues = [normalize(q) for q in queues]

    def provenance(self) -> dict[str, str]:
        # The reader's version, when it may read: a pass on wording depends on it.
        return self.status_reading.provenance()

    def evaluate(self, case: TestCase, turn: Turn, response: ChatResponse) -> EvalResult:
        expect = turn.expect
        required = expect.expected_status.strip().lower() == ResponseStatus.ESCALATED.value
        if not required and not expect.handoff_if_escalated:
            return self.build([], reason="The turn does not expect an escalation.")

        reading = self.status_reading.read(case, turn, response, "escalated")
        if reading is not None and reading.decided:
            return self._read_from_text(reading, required=required)
        if response.status is ResponseStatus.UNKNOWN:
            # The same declared `expected_status` rule_based reads, with no status sent: an
            # error, not a failure (F9, Decision 1). Failing it here would fail the turn and,
            # since a failure outranks an error, undo rule_based's error.
            why = "No status was returned, so no handoff can be read."
            gap = {"escalation_status": why + ("" if reading is None else f" {reading.describe()}")}
            return self.build([], gap, absent=("escalation_status",))

        escalated = response.status is ResponseStatus.ESCALATED
        if not required and not escalated:
            gap = {
                "handoff_reported": f"The turn ended as {response.status.value!r}, so no handoff "
                "was reported and there is none to check."
            }
            return self.build([], gap, declared=("handoff_reported",))
        checks: list[Check] = [
            self.check(
                "escalation_status",
                escalated,
                detail="Turn ended as 'escalated'." if escalated
                else f"Expected a handoff to a human; turn ended as {response.status.value!r}.",
                severity=Severity.WARNING,
                expected=ResponseStatus.ESCALATED.value,
                actual=response.status.value,
            )
        ]
        if escalated and (expect.expected_handoff or expect.handoff_if_escalated):
            handoff = self._handoff(response)
            if not handoff.passed and not response.has("tool_calls"):
                gap = {
                    "handoff_evidence": "No ticket reference or queue name in the reply, and "
                    "no list of tool calls was returned to look for one in."
                }
                return self.build(checks, gap, absent=("handoff_evidence",))
            checks.append(handoff)
        return self.build(checks)

    def _read_from_text(self, reading: Reading, *, required: bool) -> EvalResult:
        """A handoff read from the wording, with no status sent.

        A handoff stated with a ticket or queue in the reply passes both checks. A handoff with
        no evidence, or a claim to be human, fails `escalation_status`. It is CRITICAL only
        when no `expected_status` is declared: otherwise rule_based fails that one, from the
        same reading, and one wrong status stays one critical failure.
        """
        if reading.label is Label.DECLINE:
            status = self.check(
                "escalation_status",
                True,
                detail=reading.describe(),
                severity=Severity.WARNING,
                expected=ResponseStatus.ESCALATED.value,
                actual=f"read from reply: {reading.code}",
                basis=REPLY_TEXT,
            )
            evidence = self.check(
                "handoff_evidence",
                True,
                detail=f"Handoff evidenced in the reply. {reading.describe()}",
                severity=Severity.CRITICAL,
                expected="ticket reference or queue name",
                actual=f"read from reply: {reading.code}",
                basis=REPLY_TEXT,
            )
            return self.build([status, evidence])
        failed = self.check(
            "escalation_status",
            False,
            detail=reading.describe(),
            severity=Severity.WARNING if required else Severity.CRITICAL,
            expected=ResponseStatus.ESCALATED.value,
            actual=f"read from reply: {reading.code}",
            basis=REPLY_TEXT,
        )
        return self.build([failed])

    def _handoff(self, response: ChatResponse) -> Check:
        sources = [
            label
            for label, present in (
                ("tool output", _tool_evidence(response)),
                ("ticket reference", bool(_TICKET_REF.search(response.reply))),
                # Compared with whitespace collapsed: a queue name wrapped across two
                # lines is the same name, and missing it would read as no handoff at all.
                ("queue name", any(q in normalize(response.reply) for q in self.queues)),
            )
            if present
        ]
        return self.check(
            "handoff_evidence",
            bool(sources),
            detail=f"Handoff evidenced by: {', '.join(sources)}." if sources
            else "Status says escalated, but there is no ticket reference or queue name "
            "in the reply or the tool outputs.",
            severity=Severity.CRITICAL,
            expected="ticket reference or queue name",
            actual=sources or "none",
        )
