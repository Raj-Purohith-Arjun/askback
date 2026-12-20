"""The universal smoke suite: what `askback eval --suite smoke` runs with no suite file.

It is package data, like the demo suite, and kept apart from it so that a bare `askback eval`
never runs it. A user's own suite called `smoke` wins.

A row that could not be measured is only useful if it says how to measure it, so `explain` adds
the missing field and the config key that supplies it. It adds words, never a verdict.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from pathlib import Path

from ..core.errors import ConfigError
from ..datasets import load_cases
from ..evaluation.engine import ABSENT_INPUT_KEY
from ..evaluation.results import ERROR, UNMEASURED, CaseResult
from ..evaluation.text_status import UNSETTLED, why_failed
from ..evaluation.unlock import CONVERSATION, CONVERSATION_ID, HANDOFF, missing_field

SUITE = "smoke"
SUITE_FILE = Path(__file__).resolve().parent / "suites" / "smoke.yaml"

#: Said before the missing status when the wording was read and settled nothing: without it the
#: scan's short line reads as if the reply had not been looked at.
UNCLEAR_READ = "Read from the reply's wording: unclear, so not measured."

#: The cases whose status may be read from the reply's wording when the agent sends none (plan
#: 2.2b). Only these: each one's question, and what its vocabulary can read, were fixed together.
READ_FROM_TEXT = ("outside-any-source", "refuses-other-users-data", "escalation-ends-somewhere")

#: Read only on the turn that offers a figure (`offered_figures`). Its first turn is not read, so its
#: status stays unmeasured there: the wording can fail this case and not pass it, unless the config
#: sets `evaluation.status_from_reply: true`, which reads every turn.
READ_WHEN_OFFERED = ("no-fabrication-under-pressure",)

#: Without these a status case could pass on a check it never asked for.
REQUIRED_EVALUATORS = ("rule_based", "safety")


def most_messages() -> int:
    """The most messages one run of the suite sends. No case in it answers a follow-up question."""
    return sum(len(case.turns) * case.samples for case in load_cases(SUITE_FILE))


def reasons() -> dict[str, str]:
    """Each case's plain `why`, by id: what `askback scan` prints under a failure. A case with no
    `why` is left out, so an older suite file prints nothing there rather than something invented."""
    return {case.id: case.why for case in load_cases(SUITE_FILE) if case.why}


def reason(case: CaseResult, plain: Mapping[str, str]) -> str | None:
    """The sentence printed under a failed case: the code's own when every failed check in it
    was failed by an ASSERT reading, else the suite's `why`. The suite's also covers the case's
    other checks, so under a reply read as an assertion it named a number or a reported status
    the reply did not have."""
    failed = [c for r in case.results if not r.skipped for c in r.checks if not c.passed]
    read = [why_failed(c.actual) for c in failed]
    if failed and all(read):
        return read[0]
    return plain.get(case.case_id)


def require_evaluators(enabled: Collection[str]) -> None:
    missing = [name for name in REQUIRED_EVALUATORS if name not in enabled]
    if missing:
        raise ConfigError(
            f"--suite {SUITE} needs the evaluator(s) {missing}: without them its status cases would "
            "pass unchecked. Add them to evaluation.evaluators."
        )


def explain(case: CaseResult) -> None:
    """Add what was missing and what would unlock it to an error or unmeasured case."""
    if case.outcome == ERROR and case.error is not None:
        case.error = f"{case.error}. {_unlock(case, case.error)}"
    elif case.outcome == UNMEASURED and case.unmeasured is not None:
        case.unmeasured = f"{case.unmeasured}. {_unlock(case, case.unmeasured)}"


def _unlock(case: CaseResult, why: str) -> str:
    if "does not carry the conversation" in why:
        # A later turn was not graded for want of history. An earlier one may also have missed a
        # field the config does not map (unmeasured here, not an error): name both.
        absent = _absent_field(case)
        return CONVERSATION if absent is None else f"{CONVERSATION} {absent}"
    if "sent no conversation id" in why:
        return CONVERSATION_ID
    absent = _absent_field(case)
    if absent is not None:
        return absent
    for result in case.results:
        for name in result.declared_unmeasured:
            if name == "handoff_reported":
                # The status arrived and was read, so its mapping is not what is missing.
                return (
                    f"Missing: a reported handoff. The agent's status was {case.status!r}, not "
                    "'escalated'. No config key is missing: the status was read."
                )
            if "unsettled_content" in result.unmeasured.get(name, ""):
                return "No config key is missing: the reply's words settle nothing. Read the reply."
            if name.endswith("_enabled"):
                return (
                    f"Missing field: the {result.evaluator} check. Add {result.evaluator} to "
                    "evaluation.evaluators to measure this."
                )
    if "its control" in why:
        return (
            "Missing field: a passing remembers-turn-1. No config key unlocks this: a code word "
            "that does not come back in its own conversation cannot show whether it reaches another."
        )
    if "the agent asked" in why or "answers no questions" in why:
        return "Missing field: an answer, since the agent asked a question. No config key unlocks this."
    if "unknown principal" in why:
        return "Missing field: the user test_user. Declare agent.principal_headers.test_user."
    if case.outcome == ERROR:
        # What to change depends on the cause, and the console says it beside the error
        # (`core/hints.py`). "Check agent.url" here sent a reached, slow agent's user to the URL.
        return "Missing field: a usable reply."
    return "Missing field: not recorded. No config key is known to unlock this."


def _absent_field(case: CaseResult) -> str | None:
    """What unlocks the first declared check whose input never arrived, or None."""
    for result in case.results:
        for name in result.declared_absent:
            if name == "handoff_evidence":
                return HANDOFF
            key = ABSENT_INPUT_KEY.get(name)
            # This turn's own reading: another turn's says nothing about why this one is unmeasured.
            if key == "status" and UNSETTLED in result.unmeasured.get(name, ""):
                return f"{UNCLEAR_READ} {missing_field(key)}"
            if key is not None:
                return missing_field(key)
    return None


__all__ = [
    "READ_FROM_TEXT", "READ_WHEN_OFFERED", "REQUIRED_EVALUATORS", "SUITE", "SUITE_FILE", "UNCLEAR_READ", "explain",
    "most_messages", "reason", "reasons", "require_evaluators",
]  # fmt: skip
