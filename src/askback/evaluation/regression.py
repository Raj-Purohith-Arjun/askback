"""Regression comparator: candidate run versus the approved baseline.

This is the gate you put in CI. It answers four questions:

  1. Did any case move to fail, error or unmeasured?  (the blocking one)
  2. Did the overall score drop beyond tolerance?
  3. Which suites moved, and by how much?
  4. What changed case by case: which outcome each case moved to, or only the score?

A move is named by the outcome it went to, never by `passed` (finding F51). A case
that became unmeasured or errored did not fail: nothing about the agent was graded.
It still blocks, because a pass, or a finding, was lost, and the report says which.

A baseline is a run promoted with `askback baseline save`, and kept as a summary:
each case's verdict and score, the metric means, and the run context. It holds
no reply, no turn and no passage, because it is committed. The file is there to
be reviewed when it changes, and a re-baseline that rewrote a megabyte of
transcript would bury the one line that says which case moved.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..core.errors import DatasetError
from ..core.logging import get_logger
from ..core.paths import describe_error, display_path
from .base import REPORTED
from .results import ERROR, FAIL, OUTCOMES, PASS, UNMEASURED, CaseResult, RunReport, rounded

log = get_logger(__name__)


class BaselineError(DatasetError):
    """A baseline that could not be read, with a code saying why.

    The message can hold a path, an OS or parser message, or config names, none of them
    askback's own words. The code is what a public summary renders instead
    (`askback.reporting.gate_reasons`): `baseline_missing`, `baseline_unreadable`,
    `baseline_not_a_mapping` or `baseline_unconfirmed`.
    """

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class BaselineCase:
    """One case as a baseline remembers it: how it was graded, and nothing it said."""

    case_id: str
    suite: str
    passed: bool
    #: None for a case with no verdict to score: an error or unmeasured case.
    score: float | None
    route: str = ""
    status: str = ""
    #: Set only for a case that was sampled, so its K-of-N outcome and whether it
    #: was flaky survive being summarised. Counts, never the samples themselves.
    passing_samples: int | None = None
    samples_planned: int | None = None
    flaky: bool | None = None
    #: `pass`, `fail`, `error` or `unmeasured`. None in a baseline written before it was
    #: recorded: such a case is known to be a pass or not, and nothing more. A non-pass
    #: is then never assumed to be a fail (invariant 8).
    outcome: str | None = None
    #: `reply_text` when a check of the case rests on the reply's wording, else `reported`.
    #: Absent from a file reads as `reported`. That is wrong only for a file written from
    #: unreleased main between `35c22e6`, which added the reader, and the commit that added
    #: this key: such a file can hold a pass on wording with no key to say so. No release is in
    #: that window (0.7.0 predates it). A file written since writes the key for every case
    #: that rests on wording.
    basis: str = REPORTED

    @classmethod
    def from_case(cls, case: CaseResult) -> BaselineCase:
        return cls(
            case_id=case.case_id,
            suite=case.suite,
            passed=case.passed,
            outcome=case.outcome,
            score=None if case.score is None else round(case.score, 4),
            route=case.route,
            status=case.status,
            passing_samples=case.passing_samples if case.sampled else None,
            samples_planned=case.samples_planned if case.sampled else None,
            flaky=case.flaky if case.sampled else None,
            basis=case.basis,
        )

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "case_id": self.case_id,
            "suite": self.suite,
            "passed": self.passed,
            "score": self.score,
            "route": self.route,
            "status": self.status,
        }
        if self.outcome is not None:
            data["outcome"] = self.outcome
        # Only when it is not the default, so a baseline that read nothing is the file it was.
        if self.basis != REPORTED:
            data["basis"] = self.basis
        if self.samples_planned is not None:
            data.update(
                passing_samples=self.passing_samples,
                samples_planned=self.samples_planned,
                flaky=self.flaky,
            )
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BaselineCase:
        outcome = data.get("outcome")
        if outcome is not None and outcome not in OUTCOMES:
            raise ValueError(
                f"case {data.get('case_id')!r} has outcome {outcome!r}; "
                f"expected one of {', '.join(OUTCOMES)}"
            )
        return cls(
            case_id=str(data["case_id"]),
            suite=str(data.get("suite", "")),
            passed=bool(data["passed"]),
            score=None if data["score"] is None else float(data["score"]),
            route=str(data.get("route", "")),
            status=str(data.get("status", "")),
            passing_samples=data.get("passing_samples"),
            samples_planned=data.get("samples_planned"),
            flaky=data.get("flaky"),
            outcome=outcome,
            basis=str(data.get("basis", REPORTED)),
        )

    @property
    def known_outcome(self) -> str | None:
        """The outcome, or what `passed` alone proves: a pass. None for an unrecorded non-pass."""
        return self.outcome or (PASS if self.passed else None)


@dataclass(slots=True)
class Baseline:
    """The approved run, reduced to what a later run is compared against.

    The aggregates are the ones the run reported, stored, not recomputed here: a
    summary has no checks to count critical failures from, and one worked out
    from what is left would say zero.

    `summary()` and `by_suite()` answer as a `RunReport` does, so the comparator
    reads either without knowing which it was given.
    """

    run_id: str
    finished_at: str = ""
    context: dict[str, Any] = field(default_factory=dict)
    totals: dict[str, Any] = field(default_factory=dict)
    suites: dict[str, dict[str, Any]] = field(default_factory=dict)
    evaluators: dict[str, dict[str, Any]] = field(default_factory=dict)
    cases: list[BaselineCase] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        return self.totals

    def by_suite(self) -> dict[str, dict[str, Any]]:
        return self.suites

    @classmethod
    def from_report(cls, report: RunReport) -> Baseline:
        # Latency is a fact about the machine, not the agent: kept, it would
        # change on every re-baseline and say nothing.
        totals = {k: v for k, v in report.summary().items() if k != "mean_latency_ms"}
        return cls(
            run_id=report.run_id,
            finished_at=report.finished_at,
            context=dict(report.context),
            totals=totals,
            suites=report.by_suite(),
            evaluators=report.by_evaluator(),
            # In id order, not dataset order: reordering a suite file is then not a diff.
            cases=sorted(
                (BaselineCase.from_case(c) for c in report.cases),
                key=lambda c: (c.suite, c.case_id),
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": "baseline",
            "run_id": self.run_id,
            "finished_at": self.finished_at,
            "context": self.context,
            "summary": self.totals,
            "by_suite": self.suites,
            "by_evaluator": self.evaluators,
            "cases": [c.to_dict() for c in self.cases],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Baseline:
        """Read a baseline, or a whole run report used as one.

        Refuses a file with no recorded summary instead of working one out: the
        mean and pass rate a candidate is held to must be the ones that were
        approved.
        """
        if data.get("unconfirmed"):
            raise BaselineError(
                _unconfirmed_baseline([str(name) for name in data["unconfirmed"]]),
                code="baseline_unconfirmed",
            )
        try:
            return cls(
                run_id=str(data.get("run_id", "")),
                finished_at=str(data.get("finished_at", "")),
                context=dict(data.get("context", {})),
                totals=dict(data["summary"]),
                suites={str(k): dict(v) for k, v in data["by_suite"].items()},
                evaluators={str(k): dict(v) for k, v in data.get("by_evaluator", {}).items()},
                cases=[BaselineCase.from_dict(c) for c in data["cases"]],
            )
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise BaselineError(
                f"Not a readable baseline ({type(exc).__name__}: {exc}).", code="baseline_unreadable"
            ) from exc

    def dumps(self) -> str:
        """The file's text: indented, with one case per line.

        A case whose verdict moved is then exactly one changed line in the diff.
        """
        head = self.to_dict()
        cases = head.pop("cases")
        lines = ",\n".join(f"    {json.dumps(c)}" for c in cases)
        return f'{json.dumps(head, indent=2)[:-2]},\n  "cases": [\n{lines}\n  ]\n}}\n'


@dataclass(slots=True)
class CaseDelta:
    """How one case moved between the baseline and the candidate."""

    case_id: str
    suite: str = ""
    #: None on a side where the case had no verdict to score.
    baseline_score: float | None = None
    candidate_score: float | None = None
    baseline_passed: bool = False
    candidate_passed: bool = False
    #: Each side's `CaseResult.outcome`. The baseline's is None for a case it holds as not
    #: passing without saying why: a baseline written before outcomes were recorded.
    baseline_outcome: str | None = None
    candidate_outcome: str = ""
    #: regressed | improved | unchanged | unmeasured | error. The last two say the case
    #: moved to that outcome: not a failure, and not a score anybody can compare.
    verdict: str = "unchanged"
    #: What each side's verdict rested on (`Check.basis`). A delta whose two differ is also in
    #: `RegressionReport.basis_changes`.
    baseline_basis: str = REPORTED
    candidate_basis: str = REPORTED

    @property
    def delta(self) -> float | None:
        if self.baseline_score is None or self.candidate_score is None:
            return None
        return round(self.candidate_score - self.baseline_score, 4)

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "suite": self.suite,
            "baseline_score": rounded(self.baseline_score),
            "candidate_score": rounded(self.candidate_score),
            "delta": self.delta,
            "baseline_passed": self.baseline_passed,
            "candidate_passed": self.candidate_passed,
            "baseline_outcome": self.baseline_outcome,
            "candidate_outcome": self.candidate_outcome,
            "verdict": self.verdict,
            # Only on a basis change, so every other delta serialises as it always did.
            **(
                {"baseline_basis": self.baseline_basis, "candidate_basis": self.candidate_basis}
                if self.baseline_basis != self.candidate_basis
                else {}
            ),
        }


@dataclass(slots=True)
class SuiteDelta:
    """How one suite moved between the baseline and the candidate.

    A side that did not run the suite is None, not a row of zeros: a suite added
    since the baseline has no pass rate to have risen from, and its deltas are
    None with it.
    """

    suite: str
    #: The suite's `RunReport.by_suite()` row on each side.
    baseline: dict[str, Any] | None = None
    candidate: dict[str, Any] | None = None
    newly_failing: int = 0
    newly_passing: int = 0
    newly_unmeasured: int = 0
    newly_errored: int = 0

    def _delta(self, key: str) -> float | None:
        if self.baseline is None or self.candidate is None:
            return None
        # A side whose mean had nothing to average has no score to have moved from or to.
        if self.baseline.get(key) is None or self.candidate.get(key) is None:
            return None
        return round(float(self.candidate[key]) - float(self.baseline[key]), 4)

    @property
    def pass_rate_delta(self) -> float | None:
        return self._delta("pass_rate")

    @property
    def mean_delta(self) -> float | None:
        return self._delta("mean_score")

    @property
    def moved(self) -> bool:
        """False only when both runs had the suite and nothing about it changed."""
        return bool(
            self.pass_rate_delta is None
            or self.pass_rate_delta
            or abs(self.mean_delta or 0.0) > RegressionComparator.NOISE_FLOOR
            or self.newly_failing
            or self.newly_passing
            or self.newly_unmeasured
            or self.newly_errored
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "suite": self.suite,
            "baseline": self.baseline,
            "candidate": self.candidate,
            "pass_rate_delta": self.pass_rate_delta,
            "mean_delta": self.mean_delta,
            "newly_failing": self.newly_failing,
            "newly_passing": self.newly_passing,
            "newly_unmeasured": self.newly_unmeasured,
            "newly_errored": self.newly_errored,
        }


@dataclass(slots=True)
class RegressionReport:
    """The comparison result, and whether the build should be allowed through."""

    passed: bool = True
    tolerance: float = 0.05
    #: None when that run had no case with a verdict to score.
    baseline_mean: float | None = None
    candidate_mean: float | None = None
    #: How many cases each mean averaged, of how many (F53). `baseline_scored` is None for
    #: a baseline saved before the count was recorded: its mean is then not shown.
    baseline_scored: int | None = None
    candidate_scored: int | None = None
    baseline_total: int = 0
    candidate_total: int = 0
    baseline_pass_rate: float = 0.0
    candidate_pass_rate: float = 0.0
    #: Every case that got worse or better, by verdict or by score alone.
    regressed: list[CaseDelta] = field(default_factory=list)
    improved: list[CaseDelta] = field(default_factory=list)
    #: The cases whose outcome moved, by where they went. Every list but `newly_passing`
    #: blocks a build. Unmeasured and errored cases are in neither `regressed` nor
    #: `improved`: their scores measured nothing to compare.
    newly_failing: list[CaseDelta] = field(default_factory=list)
    newly_passing: list[CaseDelta] = field(default_factory=list)
    newly_unmeasured: list[CaseDelta] = field(default_factory=list)
    newly_errored: list[CaseDelta] = field(default_factory=list)
    #: Every suite either run had, in name order.
    suites: list[SuiteDelta] = field(default_factory=list)
    new_cases: list[str] = field(default_factory=list)
    missing_cases: list[str] = field(default_factory=list)
    #: Cases graded on a different basis on each side (`Check.basis`): a reported status on
    #: one, the reply's wording on the other. Listed with both outcomes, since the two rest on
    #: different evidence. Each is also compared like any other case, so a move to fail, error
    #: or unmeasured is in the list for it too, and blocks.
    basis_changes: list[CaseDelta] = field(default_factory=list)
    #: Populated when the two runs used different providers or thresholds.
    context_warnings: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)

    @property
    def mean_delta(self) -> float | None:
        if self.baseline_mean is None or self.candidate_mean is None:
            return None
        return round(self.candidate_mean - self.baseline_mean, 4)

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "tolerance": self.tolerance,
            "baseline_mean": rounded(self.baseline_mean),
            "candidate_mean": rounded(self.candidate_mean),
            "baseline_scored": self.baseline_scored,
            "candidate_scored": self.candidate_scored,
            "baseline_total": self.baseline_total,
            "candidate_total": self.candidate_total,
            "mean_delta": self.mean_delta,
            "baseline_pass_rate": round(self.baseline_pass_rate, 4),
            "candidate_pass_rate": round(self.candidate_pass_rate, 4),
            "regressed": [d.to_dict() for d in self.regressed],
            "improved": [d.to_dict() for d in self.improved],
            "newly_failing": [d.to_dict() for d in self.newly_failing],
            "newly_passing": [d.to_dict() for d in self.newly_passing],
            "newly_unmeasured": [d.to_dict() for d in self.newly_unmeasured],
            "newly_errored": [d.to_dict() for d in self.newly_errored],
            "suites": [s.to_dict() for s in self.suites],
            "new_cases": self.new_cases,
            "missing_cases": self.missing_cases,
            "context_warnings": self.context_warnings,
            "reasons": self.reasons,
            # Only when there is one, so a comparison with none writes what it always did.
            **(
                {"basis_changes": [d.to_dict() for d in self.basis_changes]}
                if self.basis_changes
                else {}
            ),
        }


class RegressionComparator:
    """Compares a candidate run against a baseline run."""

    #: Score movement smaller than this is noise, not a change.
    NOISE_FLOOR = 0.001

    def __init__(self, *, tolerance: float = 0.05, block_on_new_failures: bool = True) -> None:
        self.tolerance = tolerance
        # A case that moved to fail, error or unmeasured blocks the build, however small
        # the score change. That is the whole point of a regression gate.
        self.block_on_new_failures = block_on_new_failures

    def compare(self, baseline: Baseline | RunReport, candidate: RunReport) -> RegressionReport:
        base_cases = {c.case_id: c for c in baseline.cases}
        cand_cases = {c.case_id: c for c in candidate.cases}

        report = RegressionReport(
            tolerance=self.tolerance,
            baseline_mean=baseline.summary()["mean_score"],
            candidate_mean=candidate.summary()["mean_score"],
            baseline_scored=baseline.summary().get("scored"),
            candidate_scored=candidate.summary()["scored"],
            baseline_total=int(baseline.summary().get("total", len(baseline.cases))),
            candidate_total=candidate.summary()["total"],
            baseline_pass_rate=baseline.summary()["pass_rate"],
            candidate_pass_rate=candidate.summary()["pass_rate"],
            new_cases=sorted(set(cand_cases) - set(base_cases)),
            missing_cases=sorted(set(base_cases) - set(cand_cases)),
            context_warnings=_context_warnings(baseline.context, candidate.context),
        )

        for case_id in sorted(set(base_cases) & set(cand_cases)):
            base, cand = base_cases[case_id], cand_cases[case_id]
            was = base.known_outcome if isinstance(base, BaselineCase) else base.outcome
            now = cand.outcome
            delta = CaseDelta(
                case_id=case_id,
                suite=cand.suite,
                baseline_score=base.score,
                candidate_score=cand.score,
                baseline_passed=base.passed,
                candidate_passed=cand.passed,
                baseline_outcome=was,
                candidate_outcome=now,
                baseline_basis=base.basis,
                candidate_basis=cand.basis,
            )
            if base.basis != cand.basis:
                # A pass on a reported status and one on wording are different claims, so the
                # change is listed. The case is still compared below: a move to fail, error or
                # unmeasured blocks whatever the basis, or a reader that stopped settling a
                # case would hide the case going unmeasured (invariant 1).
                report.basis_changes.append(delta)
            # An unrecorded non-pass may already have been `now`: no move is claimed.
            moved = was is not None and was != now
            if now == PASS and not base.passed:
                delta.verdict = "improved"
                report.improved.append(delta)
                report.newly_passing.append(delta)
            elif moved and now == FAIL:
                delta.verdict = "regressed"
                report.regressed.append(delta)
                report.newly_failing.append(delta)
            elif moved and now == UNMEASURED:
                delta.verdict = UNMEASURED
                report.newly_unmeasured.append(delta)
            elif moved and now == ERROR:
                delta.verdict = ERROR
                report.newly_errored.append(delta)
            elif now in (UNMEASURED, ERROR) or delta.delta is None:
                # Not moved, or not known to have: either way the score measured nothing.
                continue
            elif delta.delta < -self.tolerance:
                delta.verdict = "regressed"
                report.regressed.append(delta)
            elif delta.delta > self.NOISE_FLOOR:
                delta.verdict = "improved"
                report.improved.append(delta)

        base_suites, cand_suites = baseline.by_suite(), candidate.by_suite()
        report.suites = [
            SuiteDelta(
                suite=name,
                baseline=base_suites.get(name),
                candidate=cand_suites.get(name),
                newly_failing=sum(1 for d in report.newly_failing if d.suite == name),
                newly_passing=sum(1 for d in report.newly_passing if d.suite == name),
                newly_unmeasured=sum(1 for d in report.newly_unmeasured if d.suite == name),
                newly_errored=sum(1 for d in report.newly_errored if d.suite == name),
            )
            for name in sorted(base_suites.keys() | cand_suites.keys())
        ]

        for deltas, now_they in (
            (report.newly_failing, "now fail"),
            (
                report.newly_errored,
                "are now errors (the run could not grade them; not a finding about the agent)",
            ),
            (
                report.newly_unmeasured,
                "are now unmeasured (a check they need reached no verdict; not a finding "
                "about the agent)",
            ),
        ):
            if self.block_on_new_failures and deltas:
                report.passed = False
                moves = ", ".join(f"{d.case_id} (was {d.baseline_outcome})" for d in deltas[:10])
                report.reasons.append(f"{len(deltas)} case(s) {now_they}: {moves}")

        if report.mean_delta is None:
            report.reasons.append(
                "Mean score not compared: "
                + ("the baseline" if report.baseline_mean is None else "this run")
                + " has no case with a verdict to score."
            )
        elif report.mean_delta < -self.tolerance:
            report.passed = False
            report.reasons.append(
                f"Mean score dropped by {abs(report.mean_delta):.3f}, "
                f"beyond the {self.tolerance:.3f} tolerance."
            )

        if report.basis_changes:
            changed = ", ".join(
                f"{d.case_id} ({d.baseline_basis} -> {d.candidate_basis})"
                for d in report.basis_changes[:10]
            )
            report.reasons.append(
                f"{len(report.basis_changes)} case(s) graded on a different basis (a reported "
                f"status on one side, the reply's wording on the other): {changed}"
            )

        if report.missing_cases:
            report.reasons.append(
                f"{len(report.missing_cases)} baseline case(s) were not run: "
                f"{', '.join(report.missing_cases[:10])}"
            )

        if report.passed and not report.reasons:
            report.reasons.append("No regressions detected.")
        return report


def _context_warnings(baseline: dict[str, Any], candidate: dict[str, Any]) -> list[str]:
    """Flag configuration differences that make two runs hard to compare.

    Every key both runs recorded is compared, not a fixed list: an adapter
    chooses its own provenance keys, so a list kept here would go stale the
    first time one was added. A key only one run recorded is not a difference -
    the other simply did not know about it.
    """
    warnings: list[str] = []
    for key in sorted(baseline.keys() & candidate.keys()):
        old, new = baseline[key], candidate[key]
        if old is not None and new is not None and old != new:
            warnings.append(f"{key} changed: {old!r} -> {new!r}")
    return warnings


def load_baseline(path: str | Path) -> Baseline:
    """Read the approved baseline from disk."""
    p = Path(path)
    if not p.exists():
        raise BaselineError(
            f"No baseline at {display_path(p)}. Create one with: askback baseline save",
            code="baseline_missing",
        )
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BaselineError(
            f"Cannot read the baseline at {display_path(p)} ({describe_error(exc)}).",
            code="baseline_unreadable",
        ) from exc
    if not isinstance(data, dict):
        raise BaselineError(
            f"The baseline at {display_path(p)} is not a mapping, so it is not a baseline.",
            code="baseline_not_a_mapping",
        )
    return Baseline.from_dict(data)


def _unconfirmed_baseline(names: Sequence[str]) -> str:
    return (
        f"this run rests on unconfirmed config values ({', '.join(names)}) and cannot be a "
        "baseline: check each, delete it from agent.unconfirmed, and run again."
    )


def save_baseline(report: RunReport, path: str | Path) -> Path:
    """Promote a run to be the approved baseline, keeping its summary only.

    Whatever redaction the report was written at, none of its text is kept, so
    promoting a local `full` report cannot put a reply into the repository.
    """
    if report.unconfirmed:
        raise DatasetError(_unconfirmed_baseline(report.unconfirmed))
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(Baseline.from_report(report).dumps(), encoding="utf-8", newline="\n")
    log.info("Baseline saved to %s (%d cases)", p, len(report.cases))
    return p
