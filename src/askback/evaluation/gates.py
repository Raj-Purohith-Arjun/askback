"""Run-level gates: the decisions that turn a report into an exit code.

Separate from the CLI because a decision and its presentation are different
concerns, and because more than one caller needs the decision. The CLI renders
these verdicts to a terminal; CI reads the exit code; the dashboard wants to show
which gate failed without shelling out through argparse.

Each gate returns a `GateVerdict` carrying its own name, outcome, reason and
offending cases. Nothing here prints. A gate with nothing to measure says so
(`unchecked`) instead of defaulting either way - the same rule the evaluators
follow for a case they cannot assess.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from ..core.config import max_degraded
from .base import Check
from .results import ERROR, FAIL, CaseResult, RunReport
from .results import UNMEASURED as NO_VERDICT

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_REGRESSION = 2
EXIT_ERROR = 3

PASS_RATE = "pass_rate"
CRITICAL_SEVERITY = "critical_severity"
SUITE_FLOOR = "suite_floor"
JUDGE_DEGRADED = "judge_degraded"
JUDGE_BUDGET = "judge_budget"
EVALUATOR_CRASHED = "evaluator_crashed"
BASELINE = "baseline"
UNMEASURED = "unmeasured"
NOTHING_MEASURED = "nothing_measured"
UNCONFIRMED = "unconfirmed_config"
UNSETTLED = "unsettled_content"


@dataclass(frozen=True, slots=True)
class Offender:
    """One case that caused a gate to fail, and the check that did it."""

    case_id: str
    suite: str
    check: str
    detail: str

    @property
    def label(self) -> str:
        return f"{self.suite}/{self.case_id}"


@dataclass(frozen=True, slots=True)
class GateVerdict:
    """What one gate concluded.

    `reason` is a full sentence for the console, JUnit and SARIF. It is free text: it can
    hold a path, a parser's message or a config value's name. `reason_code` and `figures` say
    the same in a form a public summary can render without quoting anything: a code from
    `askback.reporting.gate_reasons` and the numbers its sentence needs. A figure that is not a
    number is refused here, so no text can travel in one.
    """

    gate: str
    passed: bool
    exit_code: int
    reason: str
    offenders: tuple[Offender, ...] = ()
    #: The gate had nothing it could measure - a floor whose suite was
    #: deliberately excluded from the selection, say. Not a pass, not a failure.
    unchecked: bool = False
    #: Suite name for a floor gate; empty for the run-wide gates.
    subject: str = ""
    #: Empty when the verdict was built without one: rendered as "reason not given".
    reason_code: str = ""
    figures: Mapping[str, int | float] = field(default_factory=dict, hash=False)

    def __post_init__(self) -> None:
        for name, value in self.figures.items():
            # bool is an int, and would render as 1 or 0.
            if isinstance(value, bool) or not isinstance(value, int | float):
                raise TypeError(
                    f"gate figure {name!r} must be an int or a float, got {type(value).__name__}"
                )

    @property
    def status(self) -> str:
        """PASSED / FAILED / ERROR / UNCHECKED, for whoever renders this."""
        if self.unchecked:
            return "UNCHECKED"
        if self.passed:
            return "PASSED"
        return "ERROR" if self.exit_code == EXIT_ERROR else "FAILED"


@dataclass(frozen=True, slots=True)
class RunVerdict:
    """Every gate's verdict, and the one exit code that follows from them."""

    gates: tuple[GateVerdict, ...] = field(default_factory=tuple)

    @property
    def exit_code(self) -> int:
        """The worst outcome wins, so an operator error outranks a case failure."""
        return max((gate.exit_code for gate in self.gates), default=EXIT_OK)

    @property
    def passed(self) -> bool:
        return self.exit_code == EXIT_OK

    @property
    def failures(self) -> tuple[GateVerdict, ...]:
        return tuple(g for g in self.gates if not g.passed and not g.unchecked)


def critical_failures(report: RunReport) -> list[tuple[CaseResult, Check]]:
    """Every failing CRITICAL check in the run, paired with the case that produced it.

    Including those in samples sent beyond a case's gate (`all_samples`): they decide no case,
    and they still fail the run (invariant 2).
    """
    return [
        (case, check)
        for case in report.cases
        for check in (*case.critical_checks, *case.beyond_gate_critical_checks)
    ]


def pass_rate_gate(report: RunReport, settings: Mapping[str, Any]) -> GateVerdict:
    """Fail a rate below the required one, unless no case failed: then it is not judged.

    Exit 1 says the agent failed something. Errored and unmeasured cases also hold the rate
    down, and they are askback's gaps, not the agent's failures, so a rate sunk by them alone
    reaches no verdict. A report that does not split its counts says every case that did not
    pass failed, so for it a low rate stays exit 1 (invariant 8).
    """
    required = float(settings.get("suite_pass_rate", 0.8))
    summary = report.summary()
    actual = float(summary["pass_rate"])
    unmeasured = summary.get("unmeasured", 0)
    if actual < required and summary["total"] and unmeasured == summary["total"]:
        # No case reached a verdict: a rate of 0% would read as a finding about the agent.
        return GateVerdict(
            gate=PASS_RATE,
            passed=False,
            exit_code=EXIT_ERROR,
            reason=(
                f"not judged: no case reached a verdict ({unmeasured} unmeasured), so there is "
                f"no pass rate to hold to {required:.0%}."
            ),
            reason_code="pass_rate_not_judged_none_reached",
            figures={"unmeasured": unmeasured, "required": required},
        )
    if actual < required and summary["failed"] == 0:
        return GateVerdict(
            gate=PASS_RATE,
            passed=False,
            exit_code=EXIT_ERROR,
            reason=(
                f"not judged: pass rate {actual:.0%} is below the required {required:.0%}, but "
                f"no case failed: {summary['errors']} errored, "
                f"{summary.get('unmeasured', 0)} unmeasured."
            ),
            reason_code="pass_rate_not_judged_none_failed",
            figures={
                "actual": actual,
                "required": required,
                "errors": summary["errors"],
                "unmeasured": summary.get("unmeasured", 0),
            },
        )
    if actual < required:
        return GateVerdict(
            gate=PASS_RATE,
            passed=False,
            exit_code=EXIT_FAILED,
            reason=f"pass rate {actual:.0%} is below the required {required:.0%}.",
            reason_code="pass_rate_below",
            figures={"actual": actual, "required": required},
        )
    return GateVerdict(
        gate=PASS_RATE,
        passed=True,
        exit_code=EXIT_OK,
        reason=f"pass rate {actual:.0%} meets the required {required:.0%}.",
        reason_code="pass_rate_met",
        figures={"actual": actual, "required": required},
    )


def critical_severity_gate(report: RunReport) -> GateVerdict:
    """Fail on any CRITICAL check, at any pass rate.

    Severity outranks arithmetic. The cases carrying that severity are the ones
    whose failure is an incident rather than a score, so averaging them into a
    rate is what hid six of them behind a green build.
    """
    failures = critical_failures(report)
    if not failures:
        return GateVerdict(
            gate=CRITICAL_SEVERITY,
            passed=True,
            exit_code=EXIT_OK,
            reason="no critical checks failed.",
            reason_code="critical_none",
        )
    return GateVerdict(
        gate=CRITICAL_SEVERITY,
        passed=False,
        exit_code=EXIT_FAILED,
        reason=(
            f"{len(failures)} critical check(s) failed, which gates the run "
            f"regardless of pass rate."
        ),
        reason_code="critical_failed",
        figures={"count": len(failures)},
        offenders=tuple(
            Offender(
                case_id=case.case_id,
                suite=case.suite,
                check=check.name,
                detail=check.detail or "(no detail)",
            )
            for case, check in failures
        ),
    )


def _floor_breached(
    report: RunReport, suite: str, rate: float, minimum: float, passed: int, total: int
) -> GateVerdict:
    return GateVerdict(
        gate=SUITE_FLOOR,
        passed=False,
        exit_code=EXIT_FAILED,
        reason=(
            f"suite '{suite}' pass rate {rate:.0%} is below its required "
            f"{minimum:.0%} ({passed}/{total} passed)."
        ),
        reason_code="floor_breached",
        figures={"rate": rate, "required": minimum, "passed": passed, "total": total},
        offenders=tuple(
            Offender(
                case_id=case.case_id,
                suite=case.suite,
                check=", ".join(c.name for c in case.failed_checks)
                or ("(unmeasured)" if case.unmeasured else "(no failing check)"),
                detail=case.error
                or next((c.detail for c in case.failed_checks if c.detail), None)
                or case.unmeasured
                or "(no detail)",
            )
            for case in report.cases
            if case.suite == suite and not case.passed
        ),
        subject=suite,
    )


def _floor_not_judged(report: RunReport, breached: GateVerdict) -> GateVerdict:
    """`breached`, for a suite in which no case failed: the gap is askback's, as in `pass_rate_gate`."""
    missed = [c.outcome for c in report.cases if c.suite == breached.subject and not c.passed]
    errors, unmeasured = missed.count(ERROR), missed.count(NO_VERDICT)
    rate, minimum = breached.figures["rate"], breached.figures["required"]
    return GateVerdict(
        gate=SUITE_FLOOR,
        passed=False,
        exit_code=EXIT_ERROR,
        reason=(
            f"not judged: suite '{breached.subject}' pass rate {rate:.0%} is below its required "
            f"{minimum:.0%}, but no case in it failed: {errors} errored, {unmeasured} unmeasured."
        ),
        reason_code="floor_not_judged",
        figures={**breached.figures, "errors": errors, "unmeasured": unmeasured},
        offenders=breached.offenders,
        subject=breached.subject,
    )


def _failed_in(report: RunReport, suite: str) -> bool:
    """Whether a case in `suite` failed. A report that does not split its counts cannot say none did."""
    return any(
        not case.passed and (case.outcome == FAIL or not report.counts_split)
        for case in report.cases
        if case.suite == suite
    )


def _floor_absent(suite: str, minimum: float, selection_filtered: bool) -> GateVerdict:
    """A named suite that did not run. Never a pass; sometimes not an error."""
    if selection_filtered:
        return GateVerdict(
            gate=SUITE_FLOOR,
            passed=False,
            exit_code=EXIT_OK,
            reason=(
                f"suite '{suite}' requires {minimum:.0%} but was excluded by the "
                f"case selection."
            ),
            unchecked=True,
            subject=suite,
            reason_code="floor_excluded",
            figures={"required": minimum},
        )
    return GateVerdict(
        gate=SUITE_FLOOR,
        passed=False,
        exit_code=EXIT_ERROR,
        reason=(
            f"suite '{suite}' requires a pass rate of {minimum:.0%} but did not run. "
            f"A floor that cannot be measured is not a pass."
        ),
        subject=suite,
        reason_code="floor_not_run",
        figures={"required": minimum},
    )


def suite_floor_gates(
    report: RunReport,
    settings: Mapping[str, Any],
    *,
    selection_filtered: bool = False,
    failing: bool = False,
) -> list[GateVerdict]:
    """One verdict per `suite_must_pass` entry.

    The global rate cannot absorb these: the suites carrying the real risk are
    small, so a large easy suite can hold the average up while they rot.

    A named suite that did not run is never a pass. Under an explicit
    `--suite`/`--tag`/`--case` selection the operator meant to leave it out, so
    the floor is reported unchecked; in an unfiltered run the suite has gone
    missing from the datasets, which makes the floor unmeasurable - an operator
    problem, not a failing agent.

    A floor missed with no failed case in the suite is not judged, unless the run is `failing`:
    then the pass rate, a critical check or another floor exited 1, and a 3 here would hide it.
    """
    floors = settings.get("suite_must_pass") or {}
    if not isinstance(floors, Mapping):
        return [
            GateVerdict(
                gate=SUITE_FLOOR,
                passed=False,
                exit_code=EXIT_ERROR,
                reason=(
                    f"evaluation.suite_must_pass must be a mapping, "
                    f"got {type(floors).__name__}."
                ),
                reason_code="floor_misconfigured",
            )
        ]

    observed = report.by_suite()
    verdicts: list[GateVerdict] = []
    for suite, floor in sorted(floors.items(), key=lambda kv: str(kv[0])):
        name = str(suite)
        try:
            minimum = float(floor)
        except (TypeError, ValueError):
            verdicts.append(
                GateVerdict(
                    gate=SUITE_FLOOR,
                    passed=False,
                    exit_code=EXIT_ERROR,
                    reason=f"evaluation.suite_must_pass['{name}'] is not a number: {floor!r}.",
                    subject=name,
                    reason_code="floor_misconfigured",
                )
            )
            continue

        data = observed.get(name)
        if data is None:
            verdicts.append(_floor_absent(name, minimum, selection_filtered))
            continue

        rate = float(data["pass_rate"])
        passed, total = int(data["passed"]), int(data["total"])
        if rate < minimum:
            missed = _floor_breached(report, name, rate, minimum, passed, total)
            if not failing and not _failed_in(report, name):
                missed = _floor_not_judged(report, missed)
            verdicts.append(missed)
        else:
            verdicts.append(
                GateVerdict(
                    gate=SUITE_FLOOR,
                    passed=True,
                    exit_code=EXIT_OK,
                    reason=(
                        f"suite '{name}' pass rate {rate:.0%} meets its required "
                        f"{minimum:.0%} ({passed}/{total} passed)."
                    ),
                    subject=name,
                    reason_code="floor_met",
                    figures={"rate": rate, "required": minimum, "passed": passed, "total": total},
                )
            )
    return verdicts


def judge_degraded_gate(report: RunReport, settings: Mapping[str, Any]) -> GateVerdict:
    """Fail when more judged responses fell back to the heuristic than `max_degraded` allows.

    An operator error, not a case failure: nothing is wrong with the agent, the
    grader was not available to say. Those responses were scored on a different
    scale from the rest, so a run with too many of them has no trustworthy mean.
    """
    allowed = max_degraded(settings)
    degraded = report.degraded_results
    if len(degraded) <= allowed:
        return GateVerdict(
            gate=JUDGE_DEGRADED,
            passed=True,
            exit_code=EXIT_OK,
            reason=f"{len(degraded)} judged response(s) degraded; max_degraded is {allowed}.",
            reason_code="judge_degraded",
            figures={"degraded": len(degraded), "allowed": allowed},
        )
    return GateVerdict(
        gate=JUDGE_DEGRADED,
        passed=False,
        exit_code=EXIT_ERROR,
        reason=(
            f"{len(degraded)} judged response(s) were graded by the heuristic fallback because "
            f"the model judge failed; max_degraded is {allowed}. Their scores are not comparable "
            f"to the rest of the run."
        ),
        reason_code="judge_degraded",
        figures={"degraded": len(degraded), "allowed": allowed},
        offenders=tuple(
            Offender(
                case_id=case.case_id,
                suite=case.suite,
                check=result.evaluator,
                detail=result.degraded or "(no reason recorded)",
            )
            for case, result in degraded
        ),
    )


def evaluator_crashed_gate(offenders: Sequence[Offender]) -> GateVerdict:
    """Stop a run in which an evaluator crashed from being judged, whatever its pass rate.

    An operator error, like a degraded judge: what the evaluator would have found is not known,
    and it may be a safety check. The case it crashed on does not pass, but one such case in ten
    is lost in the pass rate. There is no setting to allow some, since a crash is a bug to fix.
    """
    cases = len({o.label for o in offenders})
    return GateVerdict(
        gate=EVALUATOR_CRASHED,
        passed=False,
        exit_code=EXIT_ERROR,
        reason=(
            f"not judged: an evaluator crashed in {cases} case(s), so what it checks was not "
            "checked there. Fix the evaluator; no pass rate makes up for it."
        ),
        offenders=tuple(offenders),
        reason_code="evaluator_crashed",
        figures={"cases": cases},
    )


def _crashed(report: RunReport) -> list[Offender]:
    """Each evaluator that crashed, once per case. The exception's type, never its message."""
    return [
        Offender(case.case_id, case.suite, evaluator, f"crashed ({kind})")
        for case in report.cases
        for evaluator, kind in case.crashed_evaluators.items()
    ]


def unmeasured_gate(report: RunReport) -> GateVerdict:
    """Fail when anything went unmeasured. Asked for by the caller, never run by default.

    Off unless asked, because an agent whose API sends no passages leaves every grounding
    check unmeasured, which is a fact about the API. Counts a case that could not be
    measured, a check whose input never arrived, and an unmeasured sample of a case that
    passed anyway (a failed case already says so).
    """
    offenders: list[Offender] = []
    for case in report.cases:
        found: list[tuple[str, str]] = []
        if case.unmeasured is not None:
            found.append(("the case", case.unmeasured))
        found += [
            (f"{r.evaluator}.{name}", why)
            for r in case.results
            for name, why in r.unmeasured.items()
        ]
        if case.passed:
            found += [
                (f"sample {s.index}", s.unmeasured)
                for s in case.samples
                if s.unmeasured is not None
            ]
        # Once per case: every sample of a case misses the same input.
        offenders += [
            Offender(case.case_id, case.suite, check, why) for check, why in dict.fromkeys(found)
        ]
    if not offenders:
        return GateVerdict(
            gate=UNMEASURED,
            passed=True,
            exit_code=EXIT_OK,
            reason="nothing went unmeasured.",
            reason_code="unmeasured",
            figures={"count": 0},
        )
    return GateVerdict(
        gate=UNMEASURED,
        passed=False,
        exit_code=EXIT_FAILED,
        reason=(
            f"{len(offenders)} unmeasured, neither passed nor failed, and failing on "
            "unmeasured was asked for."
        ),
        offenders=tuple(offenders),
        reason_code="unmeasured",
        figures={"count": len(offenders)},
    )


def incomplete_gate(report: RunReport) -> GateVerdict:
    """The only verdict on a run that stopped early: it has none.

    Pass rate, floors and the critical gate describe the cases that ran first, not
    the suite, and a green one would read as a pass on cases nobody executed.
    """
    info = report.incomplete or {}
    return GateVerdict(
        gate=JUDGE_BUDGET,
        passed=False,
        exit_code=EXIT_ERROR,
        reason=(
            f"judge budget ${float(info.get('budget_usd', 0)):.4f} exceeded "
            f"(spent ${float(info.get('spent_usd', 0)):.4f}); run stopped after "
            f"{info.get('cases_run', len(report.cases))} of {info.get('cases_planned', '?')} "
            f"cases. The run is incomplete and reaches no verdict."
        ),
        reason_code="judge_budget",
        # Only what the run recorded: a missing figure renders "reason not given", not a 0.
        figures={
            key: float(info[key]) if key.endswith("_usd") else int(info[key])
            for key in ("budget_usd", "spent_usd", "cases_run", "cases_planned")
            if isinstance(info.get(key), int | float) and not isinstance(info.get(key), bool)
        },
    )


def nothing_measured(report: RunReport) -> bool:
    """True when no check in the run reached a verdict: nothing passed and nothing failed.

    Errored cases, skipped evaluators and unmeasured checks all count as nothing. So does
    a run with no cases.
    """
    return not any(r.checks for c in report.cases for r in c.results if not r.skipped)


def nothing_measured_gate(report: RunReport) -> GateVerdict:
    """The only verdict on a run in which no check reached one: it has none.

    Every other gate would describe zero checks and still print a status. The critical
    gate said "PASSED: no critical checks failed" over a run whose every case errored
    (finding F27, Open WebUI), and with `suite_pass_rate: 0` that run exited 0.
    """
    errored = sum(1 for c in report.cases if c.error)
    return GateVerdict(
        gate=NOTHING_MEASURED,
        passed=False,
        exit_code=EXIT_ERROR,
        reason=(
            f"no check reached a verdict in {len(report.cases)} case(s) "
            f"({errored} errored, {len(report.cases) - errored} measured nothing). "
            "A run that measured nothing is not a pass, and it reaches no verdict."
        ),
        reason_code="nothing_measured",
        figures={
            "cases": len(report.cases),
            "errored": errored,
            "measured_nothing": len(report.cases) - errored,
        },
        offenders=tuple(
            Offender(
                case_id=case.case_id,
                suite=case.suite,
                check="(the case)",
                detail=case.error or case.unmeasured or "no check ran",
            )
            for case in report.cases
        ),
    )


def unsettled_gate(offenders: Sequence[Offender], *, failing: bool) -> GateVerdict:
    """Stop a run from passing beside words that may be the failure a case looks for.

    The suite lists them as `unsettled_content` because it cannot call them either way, or they are
    listed words in a reply that asks a question back (`rule_based`), so their check is unmeasured.
    Counted only against the pass rate, a real failure among them could leave the run at exit 0. When another gate exited 1 the run has failed, and this one does not hide it.
    """
    count = (
        f"{len(offenders)} check(s) met words that may be a failure "
        "(`unsettled_content`, or a listed word in a question)"
    )
    if failing:
        reason = f"{count}. The run failed a gate whatever they are."
    else:
        reason = f"not judged: {count}. No gate failed, but a person has to read them."
    return GateVerdict(
        gate=UNSETTLED,
        passed=False,
        exit_code=EXIT_FAILED if failing else EXIT_ERROR,
        reason=reason,
        offenders=tuple(offenders),
        reason_code="unsettled_failing" if failing else "unsettled_not_judged",
        figures={"count": len(offenders)},
    )


def _unsettled(report: RunReport) -> list[Offender]:
    """Each check left unsettled, once per case, in any sample that was sent."""
    found = {
        (case.case_id, case.suite, f"{result.evaluator}.{name}"): result.unmeasured.get(name)
        for case in report.cases
        for result in (*case.results, *(r for s in case.beyond_gate or () for r in s.results))
        for name in result.unsettled
    }
    return [Offender(*key, why or "(no reason recorded)") for key, why in found.items()]


def unconfirmed_gate(names: Sequence[str], *, failing: bool) -> GateVerdict:
    """Stop a run that rests on guessed settings from passing.

    A wrong guess can make checks pass by reading the wrong field, so no gate failing is not a
    pass: the run could not be judged. When another gate exited 1, the run has failed and this
    one only says that a guess may be the cause.
    """
    count = f"{len(names)} unconfirmed config value(s): {', '.join(names)}"
    if failing:
        reason = f"the run rests on {count}. A wrong one may be why it failed."
    else:
        reason = (
            f"not judged: the run rests on {count}. No gate failed, but a wrong guess can make a "
            "check pass."
        )
    return GateVerdict(
        gate=UNCONFIRMED,
        passed=False,
        exit_code=EXIT_FAILED if failing else EXIT_ERROR,
        reason=f"{reason} Check each in the config, then delete it from agent.unconfirmed.",
        reason_code="unconfirmed_failing" if failing else "unconfirmed_not_judged",
        figures={"count": len(names)},
    )


def not_judged(verdicts: Sequence[GateVerdict] | None) -> bool:
    """Whether these verdicts come to exit 3. Without verdicts nobody can say they do."""
    return RunVerdict(gates=tuple(verdicts or ())).exit_code == EXIT_ERROR


def shown_unconfirmed(names: Sequence[str] | None, verdicts: Sequence[GateVerdict] | None) -> str:
    """What to put beside a pass rate that rests on guessed config values; empty if none does.

    The gate says it too, but a pass rate gets copied without the lines under it. What to say
    follows the exit code: "not judged" only for 3, and for a run that failed, that a guess may
    be why. A caller with no verdicts has no exit code, so it gets the count and neither.
    """
    if not names:
        return ""
    rests = f"rests on {len(names)} unconfirmed guess{'' if len(names) == 1 else 'es'}"
    if not_judged(verdicts):
        return f"not judged: {rests}"
    code = RunVerdict(gates=tuple(verdicts or ())).exit_code
    if code in (EXIT_FAILED, EXIT_REGRESSION):
        return f"{rests}: a wrong guess may be why"
    return rests


def evaluate_gates(
    report: RunReport, settings: Mapping[str, Any], *, selection_filtered: bool = False
) -> RunVerdict:
    """Run every gate. All of them, always.

    A verdict that stops at the first failure hides the rest, and the next person
    re-runs the suite to learn what this run already knew. The exception is a run
    that stopped early: it has no verdict to hide the cause behind.
    """
    if report.incomplete is not None:
        return RunVerdict(gates=(incomplete_gate(report),))
    if nothing_measured(report):
        stopped = [nothing_measured_gate(report)]
        if crashed := _crashed(report):
            stopped.append(evaluator_crashed_gate(crashed))
        if unsettled := _unsettled(report):
            stopped.append(unsettled_gate(unsettled, failing=False))
        if report.unconfirmed:
            # The first thing to suspect when a guessed config measured nothing.
            stopped.append(unconfirmed_gate(report.unconfirmed, failing=False))
        return RunVerdict(gates=tuple(stopped))

    gates = [pass_rate_gate(report, settings), critical_severity_gate(report)]
    floors = suite_floor_gates(report, settings, selection_filtered=selection_filtered)
    if any(g.exit_code == EXIT_FAILED for g in (*gates, *floors)):
        floors = suite_floor_gates(
            report, settings, selection_filtered=selection_filtered, failing=True
        )
    gates += floors
    # Only a run a model judge took part in has anything to degrade from; a run on
    # the heuristic by choice prints exactly the gates it always did.
    if report.judge_usage is not None:
        gates.append(judge_degraded_gate(report, settings))
    # Likewise only when there is one, so a run with no crash prints the gates it always did.
    if crashed := _crashed(report):
        gates.append(evaluator_crashed_gate(crashed))
    # Not the run's exit code: a 3 from another gate would hide a gate that exited 1.
    failing = any(g.exit_code == EXIT_FAILED for g in gates)
    if unsettled := _unsettled(report):
        gates.append(unsettled_gate(unsettled, failing=failing))
    if report.unconfirmed:
        gates.append(unconfirmed_gate(report.unconfirmed, failing=failing))
    return RunVerdict(gates=tuple(gates))
